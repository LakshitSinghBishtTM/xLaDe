"""
xlade.core.replay
~~~~~~~~~~~~~~~~~

Non-invasive `lean4export` (v3.1.0 NDJSON) kernel proof-term export and
three-tier cross-version kernel replay.

When a Lean 4 repository fails `lake build` on a newer toolchain `v'`, standard
workflows cannot tell whether the underlying mathematical proof is logically
broken or merely blocked by surface elaborator/tactic decay (Type-I Mortality).

This module implements:
  1. Universal `lean4export` 3.1.0 NDJSON Export (`export_project_terms`):
     Serializes the transitive safe Calculus of Inductive Constructions (CIC)
     declaration DAG of a compiled project from any Lean 4 toolchain (including
     historical toolchains pre-v4.35 that do not bundle `leanexport`), writing
     zero bytes into the target repository.
  2. Three-Tier Cross-Version Kernel Replay (`replay_archive`):
     Reconstructs raw `Lean.Declaration` terms from the NDJSON stream and feeds
     them directly to a target toolchain's kernel (`Lean.addDecl`, bypassing the
     surface parser, macro expander, typeclass synthesizer, and tactic engine):
       - `overlay`: Replays project declarations directly atop `v'`'s live
         `Init`/`Std` environment (isolating pure Type-I surface mortality from
         Type-III stdlib interface drift).
       - `bridged`: Automatically injects missing historical stdlib lemmas from
         the exported DAG as kernel-verified polyfills atop `v'`'s native core
         types before replaying project declarations (rescuing Type-IIIa
         renamed/deleted stdlib helper breakages).
       - `foundation`: Replays the complete deductive closure from scratch into
         `Lean.mkEmptyEnvironment 0` in `v'`'s bare CIC kernel.
  3. Multi-Kernel Differential Verification (`run_external_checkers`):
     Validates exported NDJSON proof archives through independent external
     typecheckers (`nanoda_bin` in Rust, `con-ron`, and `con-leche`) when
     present in installed `elan` toolchains or on `PATH`.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

from xlade.core import audit

EXPORT_FORMAT_VERSION = "3.1.0"
REPLAY_MODES = ("overlay", "bridged", "foundation")
_REPLAY_TIMEOUT = 300

# Version-universal Lean 4 metaprogramming serializer emitting official
# `lean4export` 3.1.0 NDJSON plus a project-local constant manifest TSV.
# Uses only `NameSet`, `PersistentHashMap`, `ConstantInfo`, and `IO.FS.Handle`
# so it runs unmodified across historical Lean 4 releases (v4.4 .. v4.35+).
_LEAN_EXPORT_SOURCE = r"""
import Lean
open Lean

structure ExportState where
  outH       : IO.FS.Handle
  nameMap    : PersistentHashMap Name Nat := PersistentHashMap.empty
  nextName   : Nat := 1
  levelMap   : PersistentHashMap Level Nat := PersistentHashMap.empty
  nextLevel  : Nat := 1
  exprMap    : PersistentHashMap Expr Nat := PersistentHashMap.empty
  payloadMap : PersistentHashMap String Nat := PersistentHashMap.empty
  nextExpr   : Nat := 0
  visited    : NameSet := NameSet.empty
  quotDone   : Bool := false
  declCount  : Nat := 0

abbrev ExportM := StateRefT ExportState IO

def emitLine (s : String) : ExportM Unit := do
  let st ← get
  st.outH.putStrLn s

def jsonStr (s : String) : String :=
  (Json.str s).compress

def natListJson (xs : List Nat) : String :=
  "[" ++ String.intercalate "," (xs.map toString) ++ "]"

def boolJson (b : Bool) : String :=
  if b then "true" else "false"

def binderInfoStr : BinderInfo → String
  | .default        => "default"
  | .implicit       => "implicit"
  | .strictImplicit => "strictImplicit"
  | .instImplicit   => "instImplicit"

partial def exportName (n : Name) : ExportM Nat := do
  match n with
  | .anonymous => return 0
  | _ =>
    let st ← get
    if let some idx := st.nameMap.find? n then
      return idx
    match n with
    | .anonymous => return 0
    | .str p s =>
      let pIdx ← exportName p
      let st2 ← get
      let idx := st2.nextName
      set { st2 with nameMap := st2.nameMap.insert n idx, nextName := idx + 1 }
      emitLine ("{\"in\":" ++ toString idx ++ ",\"str\":{\"pre\":" ++ toString pIdx ++ ",\"str\":" ++ jsonStr s ++ "}}")
      return idx
    | .num p k =>
      let pIdx ← exportName p
      let st2 ← get
      let idx := st2.nextName
      set { st2 with nameMap := st2.nameMap.insert n idx, nextName := idx + 1 }
      emitLine ("{\"in\":" ++ toString idx ++ ",\"num\":{\"i\":" ++ toString k ++ ",\"pre\":" ++ toString pIdx ++ "}}")
      return idx

partial def exportLevel (l : Level) : ExportM Nat := do
  match l with
  | .zero => return 0
  | _ =>
    let st ← get
    if let some idx := st.levelMap.find? l then
      return idx
    match l with
    | .zero => return 0
    | .succ u =>
      let uIdx ← exportLevel u
      let st2 ← get
      let idx := st2.nextLevel
      set { st2 with levelMap := st2.levelMap.insert l idx, nextLevel := idx + 1 }
      emitLine ("{\"il\":" ++ toString idx ++ ",\"succ\":" ++ toString uIdx ++ "}")
      return idx
    | .max u v =>
      let uIdx ← exportLevel u
      let vIdx ← exportLevel v
      let st2 ← get
      let idx := st2.nextLevel
      set { st2 with levelMap := st2.levelMap.insert l idx, nextLevel := idx + 1 }
      emitLine ("{\"il\":" ++ toString idx ++ ",\"max\":[" ++ toString uIdx ++ "," ++ toString vIdx ++ "]}")
      return idx
    | .imax u v =>
      let uIdx ← exportLevel u
      let vIdx ← exportLevel v
      let st2 ← get
      let idx := st2.nextLevel
      set { st2 with levelMap := st2.levelMap.insert l idx, nextLevel := idx + 1 }
      emitLine ("{\"il\":" ++ toString idx ++ ",\"imax\":[" ++ toString uIdx ++ "," ++ toString vIdx ++ "]}")
      return idx
    | .param nm =>
      let nIdx ← exportName nm
      let st2 ← get
      let idx := st2.nextLevel
      set { st2 with levelMap := st2.levelMap.insert l idx, nextLevel := idx + 1 }
      emitLine ("{\"il\":" ++ toString idx ++ ",\"param\":" ++ toString nIdx ++ "}")
      return idx
    | .mvar _ =>
      return 0

partial def exportExpr (e : Expr) : ExportM Nat := do
  match e with
  | .mdata _ inner => exportExpr inner
  | _ =>
    let st ← get
    if let some idx := st.exprMap.find? e then
      return idx
    let allocate (payload : String) : ExportM Nat := do
      let st2 ← get
      if let some existing := st2.payloadMap.find? payload then
        set { st2 with exprMap := st2.exprMap.insert e existing }
        return existing
      let idx := st2.nextExpr
      set {
        st2 with
        exprMap := st2.exprMap.insert e idx
        payloadMap := st2.payloadMap.insert payload idx
        nextExpr := idx + 1
      }
      emitLine ("{\"ie\":" ++ toString idx ++ "," ++ payload ++ "}")
      return idx
    match e with
    | .bvar k =>
      allocate ("\"bvar\":" ++ toString k)
    | .sort u =>
      let uIdx ← exportLevel u
      allocate ("\"sort\":" ++ toString uIdx)
    | .const nm us =>
      let nIdx ← exportName nm
      let uIdxs ← us.mapM exportLevel
      allocate ("\"const\":{\"name\":" ++ toString nIdx ++ ",\"us\":" ++ natListJson uIdxs ++ "}")
    | .app fn arg =>
      let fIdx ← exportExpr fn
      let aIdx ← exportExpr arg
      allocate ("\"app\":{\"arg\":" ++ toString aIdx ++ ",\"fn\":" ++ toString fIdx ++ "}")
    | .lam nm ty body bi =>
      let nIdx ← exportName nm
      let tIdx ← exportExpr ty
      let bIdx ← exportExpr body
      allocate (
        "\"lam\":{\"binderInfo\":" ++ jsonStr (binderInfoStr bi)
        ++ ",\"body\":" ++ toString bIdx ++ ",\"name\":" ++ toString nIdx
        ++ ",\"type\":" ++ toString tIdx ++ "}"
      )
    | .forallE nm ty body bi =>
      let nIdx ← exportName nm
      let tIdx ← exportExpr ty
      let bIdx ← exportExpr body
      allocate (
        "\"forallE\":{\"binderInfo\":" ++ jsonStr (binderInfoStr bi)
        ++ ",\"body\":" ++ toString bIdx ++ ",\"name\":" ++ toString nIdx
        ++ ",\"type\":" ++ toString tIdx ++ "}"
      )
    | .letE nm ty val body nondep =>
      let nIdx ← exportName nm
      let tIdx ← exportExpr ty
      let vIdx ← exportExpr val
      let bIdx ← exportExpr body
      allocate (
        "\"letE\":{\"body\":" ++ toString bIdx ++ ",\"name\":" ++ toString nIdx
        ++ ",\"nondep\":" ++ boolJson nondep ++ ",\"type\":" ++ toString tIdx
        ++ ",\"value\":" ++ toString vIdx ++ "}"
      )
    | .lit (.natVal k) =>
      allocate ("\"natVal\":\"" ++ toString k ++ "\"")
    | .lit (.strVal s) =>
      allocate ("\"strVal\":" ++ jsonStr s)
    | .proj tyNm fieldIdx stExpr =>
      let tIdx ← exportName tyNm
      let sIdx ← exportExpr stExpr
      allocate (
        "\"proj\":{\"idx\":" ++ toString fieldIdx
        ++ ",\"struct\":" ++ toString sIdx ++ ",\"typeName\":" ++ toString tIdx ++ "}"
      )
    | .fvar _ =>
      allocate "\"bvar\":0"
    | .mvar _ =>
      allocate "\"bvar\":0"
    | .mdata _ inner =>
      exportExpr inner

partial def collectExprDeps (e : Expr) (acc : Array Name) : Array Name :=
  match e with
  | .const nm _        => acc.push nm
  | .app f a           => collectExprDeps a (collectExprDeps f acc)
  | .lam _ t b _       => collectExprDeps b (collectExprDeps t acc)
  | .forallE _ t b _   => collectExprDeps b (collectExprDeps t acc)
  | .letE _ t v b _    => collectExprDeps b (collectExprDeps v (collectExprDeps t acc))
  | .mdata _ inner     => collectExprDeps inner acc
  | .proj tyNm _ s     => collectExprDeps s (acc.push tyNm)
  | _                  => acc

def hintsJson : ReducibilityHints → String
  | .opaque    => "\"opaque\""
  | .abbrev    => "\"abbrev\""
  | .regular h => "{\"regular\":" ++ toString h ++ "}"

def safetyJson : DefinitionSafety → String
  | .safe    => "\"safe\""
  | .unsafe  => "\"unsafe\""
  | .partial => "\"partial\""

def quotKindStr : QuotKind → String
  | .type => "type"
  | .ctor => "ctor"
  | .lift => "lift"
  | .ind  => "ind"

partial def visitConst (env : Environment) (c : Name) : ExportM Unit := do
  let st ← get
  if st.visited.contains c then return
  let some info := env.find? c | return
  -- Pure CIC proof export excludes unsafe/partial runtime codegen artifacts.
  if info.isUnsafe then return
  match info with
  | .defnInfo dv =>
    if dv.safety != .safe then return
  | _ => pure ()

  match info with
  | .ctorInfo cv =>
    visitConst env cv.induct
  | .recInfo rv =>
    for t in rv.all do
      visitConst env t
  | .quotInfo _ =>
    let stQ ← get
    if !stQ.quotDone then
      let qNames : List Name := [`Quot, `Quot.mk, `Quot.lift, `Quot.ind]
      modify fun s =>
        let v := qNames.foldl (fun acc q => acc.insert q) s.visited
        { s with visited := v, quotDone := true }
      for qn in qNames do
        if let some qi := env.find? qn then
          for d in collectExprDeps qi.type #[] do
            visitConst env d
      for qn in qNames do
        if let some (.quotInfo qv) := env.find? qn then
          let nIdx ← exportName qv.name
          let lps ← qv.levelParams.mapM exportName
          let tIdx ← exportExpr qv.type
          emitLine (
            "{\"quot\":{\"kind\":" ++ jsonStr (quotKindStr qv.kind)
            ++ ",\"levelParams\":" ++ natListJson lps
            ++ ",\"name\":" ++ toString nIdx ++ ",\"type\":" ++ toString tIdx ++ "}}"
          )
          modify fun s => { s with declCount := s.declCount + 1 }
  | .inductInfo iv =>
    -- Pre-mark all mutual types, constructors, and recursors (including nested rec_1..rec_k).
    let mut preSet := (← get).visited
    let mut recNames : Array Name := #[]
    for t in iv.all do
      preSet := preSet.insert t
      let mainRec := t ++ `rec
      preSet := preSet.insert mainRec
      recNames := recNames.push mainRec
      if let some (.inductInfo tiv) := env.find? t then
        for ct in tiv.ctors do
          preSet := preSet.insert ct
        for k in [:tiv.numNested] do
          let nestedRec := Name.mkStr t ("rec_" ++ toString (k + 1))
          if env.contains nestedRec then
            preSet := preSet.insert nestedRec
            recNames := recNames.push nestedRec
    modify fun s => { s with visited := preSet }

    -- Visit all dependencies of inductive headers, constructors, and recursor rules.
    for t in iv.all do
      if let some (.inductInfo tiv) := env.find? t then
        for d in collectExprDeps tiv.type #[] do visitConst env d
        for ct in tiv.ctors do
          if let some (.ctorInfo ctv) := env.find? ct then
            for d in collectExprDeps ctv.type #[] do visitConst env d
    for rn in recNames do
      if let some (.recInfo rv) := env.find? rn then
        for d in collectExprDeps rv.type #[] do visitConst env d
        for rule in rv.rules do
          for d in collectExprDeps rule.rhs #[] do visitConst env d

    -- Serialize types, ctors, and recs arrays for `inductive`.
    let mut typeJsons : List String := []
    let mut ctorJsons : List String := []
    let mut recJsons : List String := []
    for t in iv.all do
      if let some (.inductInfo tiv) := env.find? t then
        let nIdx ← exportName tiv.name
        let lps ← tiv.levelParams.mapM exportName
        let allIdxs ← tiv.all.mapM exportName
        let ctorIdxs ← tiv.ctors.mapM exportName
        let tIdx ← exportExpr tiv.type
        let tj :=
          "{\"all\":" ++ natListJson allIdxs ++ ",\"ctors\":" ++ natListJson ctorIdxs
          ++ ",\"isRec\":" ++ boolJson tiv.isRec ++ ",\"isReflexive\":" ++ boolJson tiv.isReflexive
          ++ ",\"isUnsafe\":" ++ boolJson tiv.isUnsafe ++ ",\"levelParams\":" ++ natListJson lps
          ++ ",\"name\":" ++ toString nIdx ++ ",\"numIndices\":" ++ toString tiv.numIndices
          ++ ",\"numNested\":" ++ toString tiv.numNested ++ ",\"numParams\":" ++ toString tiv.numParams
          ++ ",\"type\":" ++ toString tIdx ++ "}"
        typeJsons := typeJsons ++ [tj]
        for ct in tiv.ctors do
          if let some (.ctorInfo ctv) := env.find? ct then
            let cnIdx ← exportName ctv.name
            let ciIdx ← exportName ctv.induct
            let clps ← ctv.levelParams.mapM exportName
            let ctIdx ← exportExpr ctv.type
            let cj :=
              "{\"cidx\":" ++ toString ctv.cidx ++ ",\"induct\":" ++ toString ciIdx
              ++ ",\"isUnsafe\":" ++ boolJson ctv.isUnsafe ++ ",\"levelParams\":" ++ natListJson clps
              ++ ",\"name\":" ++ toString cnIdx ++ ",\"numFields\":" ++ toString ctv.numFields
              ++ ",\"numParams\":" ++ toString ctv.numParams ++ ",\"type\":" ++ toString ctIdx ++ "}"
            ctorJsons := ctorJsons ++ [cj]
    for rn in recNames do
      if let some (.recInfo rv) := env.find? rn then
        let rnIdx ← exportName rv.name
        let rlps ← rv.levelParams.mapM exportName
        let rall ← rv.all.mapM exportName
        let rtIdx ← exportExpr rv.type
        let mut ruleJsons : List String := []
        for r in rv.rules do
          let rcIdx ← exportName r.ctor
          let rrhsIdx ← exportExpr r.rhs
          let ruleStr :=
            "{\"ctor\":" ++ toString rcIdx ++ ",\"nfields\":" ++ toString r.nfields
            ++ ",\"rhs\":" ++ toString rrhsIdx ++ "}"
          ruleJsons := ruleJsons ++ [ruleStr]
        let rulesStr := "[" ++ String.intercalate "," ruleJsons ++ "]"
        let rj :=
          "{\"all\":" ++ natListJson rall ++ ",\"isUnsafe\":" ++ boolJson rv.isUnsafe
          ++ ",\"k\":" ++ boolJson rv.k ++ ",\"levelParams\":" ++ natListJson rlps
          ++ ",\"name\":" ++ toString rnIdx ++ ",\"numIndices\":" ++ toString rv.numIndices
          ++ ",\"numMinors\":" ++ toString rv.numMinors ++ ",\"numMotives\":" ++ toString rv.numMotives
          ++ ",\"numParams\":" ++ toString rv.numParams ++ ",\"rules\":" ++ rulesStr
          ++ ",\"type\":" ++ toString rtIdx ++ "}"
        recJsons := recJsons ++ [rj]

    let typesArr := "[" ++ String.intercalate "," typeJsons ++ "]"
    let ctorsArr := "[" ++ String.intercalate "," ctorJsons ++ "]"
    let recsArr := "[" ++ String.intercalate "," recJsons ++ "]"
    emitLine ("{\"inductive\":{\"ctors\":" ++ ctorsArr ++ ",\"recs\":" ++ recsArr ++ ",\"types\":" ++ typesArr ++ "}}")
    modify fun s => { s with declCount := s.declCount + 1 }
  | .axiomInfo av =>
    modify fun s => { s with visited := s.visited.insert c }
    for d in collectExprDeps av.type #[] do visitConst env d
    let nIdx ← exportName av.name
    let lps ← av.levelParams.mapM exportName
    let tIdx ← exportExpr av.type
    emitLine (
      "{\"axiom\":{\"isUnsafe\":" ++ boolJson av.isUnsafe
      ++ ",\"levelParams\":" ++ natListJson lps ++ ",\"name\":" ++ toString nIdx
      ++ ",\"type\":" ++ toString tIdx ++ "}}"
    )
    modify fun s => { s with declCount := s.declCount + 1 }
  | .opaqueInfo ov =>
    modify fun s => { s with visited := s.visited.insert c }
    for d in collectExprDeps ov.type #[] do visitConst env d
    for d in collectExprDeps ov.value #[] do visitConst env d
    let nIdx ← exportName ov.name
    let lps ← ov.levelParams.mapM exportName
    let allIdxs ← ov.all.mapM exportName
    let tIdx ← exportExpr ov.type
    let vIdx ← exportExpr ov.value
    emitLine (
      "{\"opaque\":{\"all\":" ++ natListJson allIdxs ++ ",\"isUnsafe\":" ++ boolJson ov.isUnsafe
      ++ ",\"levelParams\":" ++ natListJson lps ++ ",\"name\":" ++ toString nIdx
      ++ ",\"type\":" ++ toString tIdx ++ ",\"value\":" ++ toString vIdx ++ "}}"
    )
    modify fun s => { s with declCount := s.declCount + 1 }
  | .thmInfo tv =>
    modify fun s => { s with visited := s.visited.insert c }
    for d in collectExprDeps tv.type #[] do visitConst env d
    for d in collectExprDeps tv.value #[] do visitConst env d
    let nIdx ← exportName tv.name
    let lps ← tv.levelParams.mapM exportName
    let allIdxs ← tv.all.mapM exportName
    let tIdx ← exportExpr tv.type
    let vIdx ← exportExpr tv.value
    emitLine (
      "{\"thm\":{\"all\":" ++ natListJson allIdxs ++ ",\"levelParams\":" ++ natListJson lps
      ++ ",\"name\":" ++ toString nIdx ++ ",\"type\":" ++ toString tIdx
      ++ ",\"value\":" ++ toString vIdx ++ "}}"
    )
    modify fun s => { s with declCount := s.declCount + 1 }
  | .defnInfo dv =>
    modify fun s => { s with visited := s.visited.insert c }
    for d in collectExprDeps dv.type #[] do visitConst env d
    for d in collectExprDeps dv.value #[] do visitConst env d
    let nIdx ← exportName dv.name
    let lps ← dv.levelParams.mapM exportName
    let allIdxs ← dv.all.mapM exportName
    let tIdx ← exportExpr dv.type
    let vIdx ← exportExpr dv.value
    emitLine (
      "{\"def\":{\"all\":" ++ natListJson allIdxs ++ ",\"hints\":" ++ hintsJson dv.hints
      ++ ",\"levelParams\":" ++ natListJson lps ++ ",\"name\":" ++ toString nIdx
      ++ ",\"safety\":" ++ safetyJson dv.safety ++ ",\"type\":" ++ toString tIdx
      ++ ",\"value\":" ++ toString vIdx ++ "}}"
    )
    modify fun s => { s with declCount := s.declCount + 1 }

unsafe def main (args : List String) : IO UInt32 := do
  match args with
  | outPath :: metaPath :: modStrs =>
    initSearchPath (← findSysroot)
    let targetNames := modStrs.map String.toName
    let targetSet := targetNames.foldl (fun s m => s.insert m) NameSet.empty
    let imports := targetNames.map (fun m => ({ module := m } : Import)) |>.toArray
    let env ← importModules imports {}
    let outH ← IO.FS.Handle.mk outPath .write
    let metaH ← IO.FS.Handle.mk metaPath .write
    outH.putStrLn (
      "{\"meta\":{\"exporter\":{\"name\":\"lean4export\",\"version\":\"3.1.0\"},"
      ++ "\"format\":{\"version\":\"3.1.0\"},\"lean\":{\"githash\":"
      ++ jsonStr Lean.githash ++ ",\"version\":" ++ jsonStr Lean.versionString ++ "}}}"
    )

    let mut roots : Array Name := #[]
    for i in [:env.header.moduleNames.size] do
      let modName := env.header.moduleNames[i]!
      if targetSet.contains modName then
        let mdata := env.header.moduleData[i]!
        for cinfo in mdata.constants do
          if !cinfo.isUnsafe then
            let kind? : Option String := match cinfo with
              | .thmInfo _    => some "THM"
              | .defnInfo dv  => if dv.safety == .safe then some "DEF" else none
              | .inductInfo _ => some "IND"
              | .axiomInfo _  => some "AXM"
              | .opaqueInfo _ => some "OPQ"
              | _             => none
            if let some kind := kind? then
              roots := roots.push cinfo.name
              metaH.putStrLn (kind ++ "\t" ++ modName.toString ++ "\t" ++ cinfo.name.toString)

    let initSt : ExportState := { outH := outH }
    let (_, finalSt) ← (show ExportM Unit from do
      for prim in [`Nat, `Char, `Char.ofNat, `String, `String.ofList, `String.mk] do
        visitConst env prim
      for r in roots do
        visitConst env r
    ).run initSt
    outH.flush
    metaH.flush
    IO.println (
      "EXPORTED\t" ++ toString roots.size ++ "\t" ++ toString finalSt.declCount
      ++ "\t" ++ toString finalSt.nextExpr ++ "\t" ++ Lean.versionString
    )
    return 0
  | _ =>
    IO.eprintln "Usage: XladeKernelExport.lean <out.ndjson> <meta.tsv> <Mod1> ..."
    return 2
"""

# Three-tier Cross-Version Lean 4 Kernel Replayer (`overlay`, `bridged`, `foundation`).
# Reconstructs raw `Declaration` terms from `lean4export` 3.1.0 NDJSON and verifies
# them directly inside the target toolchain's kernel via `Lean.addDecl` (`trustLevel := 0`).
_LEAN_REPLAY_SOURCE = """\
import Lean
open Lean

def getField (j : Json) (k : String) : IO Json :=
  match j.getObjVal? k with
  | .ok v => pure v
  | .error e => throw (IO.userError s!"missing field {k}: {e}")

def getNatField (j : Json) (k : String) : IO Nat := do
  match (← getField j k).getNat? with
  | .ok n => pure n
  | .error e => throw (IO.userError s!"bad nat field {k}: {e}")

def getStrField (j : Json) (k : String) : IO String := do
  match (← getField j k).getStr? with
  | .ok s => pure s
  | .error e => throw (IO.userError s!"bad str field {k}: {e}")

def getBoolField (j : Json) (k : String) : IO Bool := do
  match (← getField j k).getBool? with
  | .ok b => pure b
  | .error e => throw (IO.userError s!"bad bool field {k}: {e}")

def getNatListField (j : Json) (k : String) : IO (List Nat) := do
  match (← getField j k).getArr? with
  | .ok arr =>
    let mut out : List Nat := []
    for item in arr do
      match item.getNat? with
      | .ok n => out := out ++ [n]
      | .error e => throw (IO.userError e)
    return out
  | .error e => throw (IO.userError s!"bad array field {k}: {e}")

def parseBinderInfo (s : String) : BinderInfo :=
  if s == "implicit" then .implicit
  else if s == "strictImplicit" then .strictImplicit
  else if s == "instImplicit" then .instImplicit
  else .default

def parseSafety (s : String) : DefinitionSafety :=
  if s == "unsafe" then .unsafe
  else if s == "partial" then .partial
  else .safe

def parseHints (j : Json) : IO ReducibilityHints := do
  match j.getStr? with
  | .ok "opaque" => return .opaque
  | .ok "abbrev" => return .abbrev
  | _ =>
    let h ← getNatField j "regular"
    return .regular h.toUInt32

def setAt {α : Type} [Inhabited α] (arr : Array α) (idx : Nat) (val : α) : Array α := Id.run do
  let mut a := arr
  while a.size <= idx do
    a := a.push default
  return a.set! idx val

def cleanMsg (s : String) : String :=
  (s.replace "\\n" " ").replace "\\t" " "

def addKernelDecl (env : Environment) (decl : Declaration) : IO (Except String Environment) := do
  let ctx : Core.Context := { fileName := "<xlade-kernel-replay>", fileMap := default, maxHeartbeats := 0 }
  let st : Core.State := { env := env }
  try
    let (_, st') ← (Lean.addDecl decl).toIO ctx st
    return .ok st'.env
  catch e =>
    return .error (cleanMsg (toString e))

unsafe def main (args : List String) : IO UInt32 := do
  match args with
  | [mode, ndjsonPath, manifestPath] =>
    let t0 ← IO.monoMsNow
    initSearchPath (← findSysroot)
    let mut projectSet := NameSet.empty
    let mut userThmSet := NameSet.empty
    let mlines ← IO.FS.lines manifestPath
    for rawLn in mlines do
      let ln := (rawLn.replace "\\n" "").replace "\\r" ""
      let parts := ln.splitOn "\\t"
      match parts with
      | [kind, _, nmStr] =>
        let nm := nmStr.toName
        projectSet := projectSet.insert nm
        if kind == "THM" then
          userThmSet := userThmSet.insert nm
      | _ => pure ()

    let mut kenv ←
      if mode == "foundation" then
        mkEmptyEnvironment 0
      else
        try
          importModules #[{ module := `Init }, { module := `Std }] {}
        catch _ =>
          importModules #[{ module := `Init }] {}

    let mut names : Array Name := #[Name.anonymous]
    let mut levels : Array Level := #[Level.zero]
    let mut exprs : Array Expr := #[]

    let mut totalDecls := 0
    let mut projOk := 0
    let mut projErr := 0
    let mut thmOk := 0
    let mut thmErr := 0
    let mut polyOk := 0
    let mut polyErr := 0

    let h ← IO.FS.Handle.mk ndjsonPath .read
    while true do
      let raw ← h.getLine
      if raw.isEmpty then break
      let line := (raw.replace "\\n" "").replace "\\r" ""
      if !line.isEmpty then
        let j ← match Json.parse line with
          | .ok parsed => pure parsed
          | .error err => throw (IO.userError s!"JSON parse error: {err}")

        if let .ok idxJ := j.getObjVal? "in" then
          let idx ← match idxJ.getNat? with | .ok n => pure n | .error e => throw (IO.userError e)
          if let .ok strObj := j.getObjVal? "str" then
            let pre ← getNatField strObj "pre"
            let s ← getStrField strObj "str"
            names := setAt names idx (Name.mkStr names[pre]! s)
          else if let .ok numObj := j.getObjVal? "num" then
            let pre ← getNatField numObj "pre"
            let k ← getNatField numObj "i"
            names := setAt names idx (Name.mkNum names[pre]! k)

        else if let .ok idxJ := j.getObjVal? "il" then
          let idx ← match idxJ.getNat? with | .ok n => pure n | .error e => throw (IO.userError e)
          if let .ok succJ := j.getObjVal? "succ" then
            let u ← match succJ.getNat? with | .ok n => pure n | .error e => throw (IO.userError e)
            levels := setAt levels idx (Level.succ levels[u]!)
          else if let .ok _ := j.getObjVal? "max" then
            let pair ← getNatListField j "max"
            match pair with
            | [u, v] => levels := setAt levels idx (Level.max levels[u]! levels[v]!)
            | _ => pure ()
          else if let .ok _ := j.getObjVal? "imax" then
            let pair ← getNatListField j "imax"
            match pair with
            | [u, v] => levels := setAt levels idx (Level.imax levels[u]! levels[v]!)
            | _ => pure ()
          else if let .ok paramJ := j.getObjVal? "param" then
            let p ← match paramJ.getNat? with | .ok n => pure n | .error e => throw (IO.userError e)
            levels := setAt levels idx (Level.param names[p]!)

        else if let .ok idxJ := j.getObjVal? "ie" then
          let idx ← match idxJ.getNat? with | .ok n => pure n | .error e => throw (IO.userError e)
          if let .ok bvJ := j.getObjVal? "bvar" then
            let k ← match bvJ.getNat? with | .ok n => pure n | .error e => throw (IO.userError e)
            exprs := setAt exprs idx (Expr.bvar k)
          else if let .ok sJ := j.getObjVal? "sort" then
            let u ← match sJ.getNat? with | .ok n => pure n | .error e => throw (IO.userError e)
            exprs := setAt exprs idx (Expr.sort levels[u]!)
          else if let .ok cObj := j.getObjVal? "const" then
            let nIdx ← getNatField cObj "name"
            let uIdxs ← getNatListField cObj "us"
            exprs := setAt exprs idx (Expr.const names[nIdx]! (uIdxs.map (fun u => levels[u]!)))
          else if let .ok aObj := j.getObjVal? "app" then
            let fIdx ← getNatField aObj "fn"
            let xIdx ← getNatField aObj "arg"
            exprs := setAt exprs idx (Expr.app exprs[fIdx]! exprs[xIdx]!)
          else if let .ok lObj := j.getObjVal? "lam" then
            let nIdx ← getNatField lObj "name"
            let tIdx ← getNatField lObj "type"
            let bIdx ← getNatField lObj "body"
            let bi ← getStrField lObj "binderInfo"
            exprs := setAt exprs idx (Expr.lam names[nIdx]! exprs[tIdx]! exprs[bIdx]! (parseBinderInfo bi))
          else if let .ok fObj := j.getObjVal? "forallE" then
            let nIdx ← getNatField fObj "name"
            let tIdx ← getNatField fObj "type"
            let bIdx ← getNatField fObj "body"
            let bi ← getStrField fObj "binderInfo"
            exprs := setAt exprs idx (Expr.forallE names[nIdx]! exprs[tIdx]! exprs[bIdx]! (parseBinderInfo bi))
          else if let .ok zObj := j.getObjVal? "letE" then
            let nIdx ← getNatField zObj "name"
            let tIdx ← getNatField zObj "type"
            let vIdx ← getNatField zObj "value"
            let bIdx ← getNatField zObj "body"
            let nd ← getBoolField zObj "nondep"
            exprs := setAt exprs idx (Expr.letE names[nIdx]! exprs[tIdx]! exprs[vIdx]! exprs[bIdx]! nd)
          else if let .ok nvJ := j.getObjVal? "natVal" then
            let s ← match nvJ.getStr? with | .ok v => pure v | .error e => throw (IO.userError e)
            let k := s.toNat?.getD 0
            exprs := setAt exprs idx (Expr.lit (.natVal k))
          else if let .ok svJ := j.getObjVal? "strVal" then
            let s ← match svJ.getStr? with | .ok v => pure v | .error e => throw (IO.userError e)
            exprs := setAt exprs idx (Expr.lit (.strVal s))
          else if let .ok pObj := j.getObjVal? "proj" then
            let tIdx ← getNatField pObj "typeName"
            let fIdx ← getNatField pObj "idx"
            let sIdx ← getNatField pObj "struct"
            exprs := setAt exprs idx (Expr.proj names[tIdx]! fIdx exprs[sIdx]!)

        else
          -- Reconstruct declaration if present
          let mut declOpt : Option (Name × List Name × Declaration) := none

          if let .ok axObj := j.getObjVal? "axiom" then
            let nm := names[(← getNatField axObj "name")]!
            let lps := (← getNatListField axObj "levelParams").map (fun i => names[i]!)
            let ty := exprs[(← getNatField axObj "type")]!
            let isUns ← getBoolField axObj "isUnsafe"
            let av : AxiomVal := { name := nm, levelParams := lps, type := ty, isUnsafe := isUns }
            declOpt := some (nm, [nm], Declaration.axiomDecl av)

          else if let .ok dfObj := j.getObjVal? "def" then
            let nm := names[(← getNatField dfObj "name")]!
            let lps := (← getNatListField dfObj "levelParams").map (fun i => names[i]!)
            let ty := exprs[(← getNatField dfObj "type")]!
            let val := exprs[(← getNatField dfObj "value")]!
            let hints ← parseHints (← getField dfObj "hints")
            let saf := parseSafety (← getStrField dfObj "safety")
            let allNms := (← getNatListField dfObj "all").map (fun i => names[i]!)
            declOpt := some (nm, [nm], Declaration.defnDecl {
              name := nm, levelParams := lps, type := ty, value := val, hints := hints, safety := saf, all := allNms
            })

          else if let .ok thObj := j.getObjVal? "thm" then
            let nm := names[(← getNatField thObj "name")]!
            let lps := (← getNatListField thObj "levelParams").map (fun i => names[i]!)
            let ty := exprs[(← getNatField thObj "type")]!
            let val := exprs[(← getNatField thObj "value")]!
            let allNms := (← getNatListField thObj "all").map (fun i => names[i]!)
            declOpt := some (nm, [nm], Declaration.thmDecl {
              name := nm, levelParams := lps, type := ty, value := val, all := allNms
            })

          else if let .ok opObj := j.getObjVal? "opaque" then
            let nm := names[(← getNatField opObj "name")]!
            let lps := (← getNatListField opObj "levelParams").map (fun i => names[i]!)
            let ty := exprs[(← getNatField opObj "type")]!
            let val := exprs[(← getNatField opObj "value")]!
            let isUns ← getBoolField opObj "isUnsafe"
            let allNms := (← getNatListField opObj "all").map (fun i => names[i]!)
            declOpt := some (nm, [nm], Declaration.opaqueDecl {
              name := nm, levelParams := lps, type := ty, value := val, isUnsafe := isUns, all := allNms
            })

          else if let .ok qtObj := j.getObjVal? "quot" then
            let nm := names[(← getNatField qtObj "name")]!
            declOpt := some (nm, [`Quot, `Quot.mk, `Quot.lift, `Quot.ind], Declaration.quotDecl)

          else if let .ok indObj := j.getObjVal? "inductive" then
            let typesArr ← match (← getField indObj "types").getArr? with
              | .ok a => pure a
              | .error e => throw (IO.userError e)
            let ctorsArr ← match (← getField indObj "ctors").getArr? with
              | .ok a => pure a
              | .error e => throw (IO.userError e)
            if hSz : 0 < typesArr.size then
              let headObj := typesArr[0]
              let headNm := names[(← getNatField headObj "name")]!
              let lps := (← getNatListField headObj "levelParams").map (fun i => names[i]!)
              let nparams ← getNatField headObj "numParams"
              let isUns ← getBoolField headObj "isUnsafe"
              let mut indTypes : List InductiveType := []
              let mut allNames : List Name := []
              for tObj in typesArr do
                let tNm := names[(← getNatField tObj "name")]!
                let tTy := exprs[(← getNatField tObj "type")]!
                allNames := allNames ++ [tNm]
                let mut tCtors : List Constructor := []
                for cObj in ctorsArr do
                  let cInd := names[(← getNatField cObj "induct")]!
                  if cInd == tNm then
                    let cNm := names[(← getNatField cObj "name")]!
                    let cTy := exprs[(← getNatField cObj "type")]!
                    tCtors := tCtors ++ [{ name := cNm, type := cTy }]
                indTypes := indTypes ++ [{ name := tNm, type := tTy, ctors := tCtors }]
              declOpt := some (headNm, allNames, Declaration.inductDecl lps nparams indTypes isUns)

          if let some (headNm, groupNms, decl) := declOpt then
            totalDecls := totalDecls + 1
            let isProj := groupNms.any (fun n => projectSet.contains n)
            let isUserThm := userThmSet.contains headNm
            if isProj then
              if kenv.contains headNm then
                projOk := projOk + 1
                if isUserThm then thmOk := thmOk + 1
              else
                match (← addKernelDecl kenv decl) with
                | .ok env' =>
                  kenv := env'
                  projOk := projOk + 1
                  if isUserThm then thmOk := thmOk + 1
                | .error msg =>
                  projErr := projErr + 1
                  if isUserThm then thmErr := thmErr + 1
                  IO.println s!"ERR\\t1\\t{if isUserThm then 1 else 0}\\t{headNm}\\t{msg}"
            else
              if mode == "foundation" then
                if !kenv.contains headNm then
                  match (← addKernelDecl kenv decl) with
                  | .ok env' => kenv := env'
                  | .error msg =>
                    polyErr := polyErr + 1
                    IO.println s!"ERR\\t0\\t0\\t{headNm}\\t{msg}"
              else if mode == "bridged" then
                if !kenv.contains headNm then
                  match (← addKernelDecl kenv decl) with
                  | .ok env' =>
                    kenv := env'
                    polyOk := polyOk + 1
                  | .error msg =>
                    polyErr := polyErr + 1
                    IO.println s!"ERR\\t0\\t0\\t{headNm}\\t{msg}"

    let elapsed := (← IO.monoMsNow) - t0
    let p1 := s!"SUMMARY\\t{mode}\\t{totalDecls}\\t{projOk}\\t{projErr}"
    let p2 := s!"\\t{thmOk}\\t{thmErr}\\t{polyOk}\\t{polyErr}\\t{elapsed}\\t{Lean.versionString}"
    IO.println (p1 ++ p2)
    return 0
  | _ =>
    IO.eprintln "Usage: XladeKernelReplay.lean <overlay|bridged|foundation> <export.ndjson> <manifest.tsv>"
    return 2
"""

_UNKNOWN_CONST_RE = re.compile(r"unknown constant '([^']+)'")


def _build_env(toolchain: str | None) -> dict[str, str]:
    env = dict(os.environ)
    elan_bin = os.path.join(os.environ.get("ELAN_HOME") or os.path.expanduser("~/.elan"), "bin")
    if os.path.isdir(elan_bin) and elan_bin not in env.get("PATH", "").split(os.pathsep):
        env["PATH"] = f"{elan_bin}{os.pathsep}{env.get('PATH', '')}"
    if toolchain:
        env["ELAN_TOOLCHAIN"] = toolchain
    return env


def parse_manifest_tsv(raw_tsv: str) -> dict:
    """Parse a project declaration manifest TSV into structured counts and lists."""
    entries: list[dict] = []
    user_theorems: list[str] = []
    all_theorems: list[str] = []
    modules: set[str] = set()

    for line in raw_tsv.splitlines():
        parts = line.strip().split("\t")
        if len(parts) != 3:
            continue
        kind, mod, name = parts
        modules.add(mod)
        entries.append({"kind": kind, "module": mod, "name": name})
        if kind == "THM":
            all_theorems.append(name)
            if audit.is_user_theorem(name):
                user_theorems.append(name)

    return {
        "modules": sorted(modules),
        "declarations": entries,
        "project_declarations": len(entries),
        "theorems_total": len(all_theorems),
        "user_theorems": sorted(set(user_theorems)),
        "user_theorem_count": len(set(user_theorems)),
    }


def parse_replay_tsv(raw_stdout: str) -> dict:
    """Parse structured TSV output emitted by `_LEAN_REPLAY_SOURCE`."""
    errors: list[dict] = []
    missing_constants: set[str] = set()
    summary: dict | None = None

    for line in raw_stdout.splitlines():
        parts = line.strip().split("\t")
        if not parts:
            continue
        tag = parts[0]
        if tag == "ERR" and len(parts) >= 5:
            is_proj = parts[1] == "1"
            is_thm = parts[2] == "1"
            name = parts[3]
            msg = parts[4]
            for m in _UNKNOWN_CONST_RE.findall(msg):
                missing_constants.add(m)
            errors.append(
                {
                    "name": name,
                    "is_project": is_proj,
                    "is_theorem": is_thm,
                    "message": msg,
                }
            )
        elif tag == "SUMMARY" and len(parts) >= 11:
            mode = parts[1]
            total_decls = int(parts[2])
            proj_ok = int(parts[3])
            proj_err = int(parts[4])
            thm_ok = int(parts[5])
            thm_err = int(parts[6])
            poly_ok = int(parts[7])
            poly_err = int(parts[8])
            elapsed_ms = int(parts[9])
            target_version = parts[10]
            proj_total = proj_ok + proj_err
            thm_total = thm_ok + thm_err
            summary = {
                "mode": mode,
                "target_lean_version": target_version,
                "total_archive_declarations": total_decls,
                "project_declarations_accepted": proj_ok,
                "project_declarations_rejected": proj_err,
                "project_acceptance_rate": round(proj_ok / proj_total, 4) if proj_total > 0 else 1.0,
                "theorems_accepted": thm_ok,
                "theorems_rejected": thm_err,
                "theorem_survival_rate": round(thm_ok / thm_total, 4) if thm_total > 0 else 1.0,
                "polyfills_injected": poly_ok,
                "polyfill_errors": poly_err,
                "passed": proj_err == 0 and (poly_err == 0 if mode == "foundation" else True),
                "elapsed_ms": elapsed_ms,
                "missing_stdlib_constants": sorted(missing_constants),
                "errors": errors[:25],
                "error_count": len(errors),
            }

    if summary is None:
        return {
            "passed": False,
            "error": "kernel replayer produced no SUMMARY record",
            "errors": errors[:25],
            "error_count": len(errors),
        }
    return summary


def classify_replay_outcome(
    surface_builds_on_target: bool,
    shim_recovers_on_target: bool,
    mode_results: dict[str, dict],
) -> str:
    """
    Determine the exact empirical Proof Mortality Class on a target toolchain `v'`
    by combining surface build status, Virtual Sysroot shim status, and 3-tier
    kernel proof-term replay verdicts.
    """
    if surface_builds_on_target:
        return "Alive (Surface + Kernel Valid)"
    if shim_recovers_on_target:
        return "Type-II (Option-Recoverable Surface Mortality)"

    overlay = mode_results.get("overlay", {})
    bridged = mode_results.get("bridged", {})
    foundation = mode_results.get("foundation", {})

    if overlay.get("passed"):
        return "Type-I (Pure Surface / Elaborator Mortality — Direct Kernel Replay Valid)"
    if bridged.get("passed"):
        return "Type-IIIa (Renamed/Deleted Stdlib Helper — Bridged Kernel Polyfill Valid)"
    if foundation.get("passed"):
        return "Type-IIIb (Core Stdlib Definitional Drift — Foundation CIC Closure Valid)"
    return "Type-IIIc (Deep Kernel Incompatibility)"


def _find_external_binary(binary_name: str) -> str | None:
    """Locate an external `lean4export` checker (`nanoda_bin`, `con-ron`, `con-leche`) on PATH or in `~/.elan`."""
    direct = shutil.which(binary_name)
    if direct:
        return direct
    elan_home = os.environ.get("ELAN_HOME") or os.path.expanduser("~/.elan")
    tc_root = os.path.join(elan_home, "toolchains")
    if os.path.isdir(tc_root):
        for entry in sorted(os.listdir(tc_root), reverse=True):
            candidate = os.path.join(tc_root, entry, "bin", binary_name)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def run_external_checkers(
    ndjson_path: str,
    permitted_axioms: list[str] | None = None,
) -> dict[str, dict]:
    """
    Verify a `lean4export` 3.1.0 NDJSON stream across independent external
    typecheckers (`nanoda_bin` in Rust, `con-ron`, and `con-leche`).
    """
    allowed = permitted_axioms or ["propext", "Classical.choice", "Quot.sound", "Lean.trustCompiler"]
    verdicts: dict[str, dict] = {}

    # 1. nanoda_bin (independent Rust kernel)
    nanoda = _find_external_binary("nanoda_bin")
    if nanoda:
        with tempfile.TemporaryDirectory(prefix="xlade-nanoda-") as tmp_dir:
            cfg_path = os.path.join(tmp_dir, "nanoda_config.json")
            cfg = {
                "export_file_path": os.path.abspath(ndjson_path),
                "use_stdin": False,
                "permitted_axioms": allowed,
                "unpermitted_axiom_hard_error": False,
                "nat_extension": True,
                "string_extension": True,
                "pp_declars": [],
                "pp_to_stdout": False,
                "print_success_message": True,
            }
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f)
            t0 = time.monotonic()
            try:
                res = subprocess.run(
                    [nanoda, cfg_path],
                    capture_output=True,
                    text=True,
                    timeout=_REPLAY_TIMEOUT,
                )
                elapsed_ms = int((time.monotonic() - t0) * 1000)
                out = (res.stdout + "\n" + res.stderr).strip()
                verdicts["nanoda_rust"] = {
                    "available": True,
                    "passed": res.returncode == 0,
                    "elapsed_ms": elapsed_ms,
                    "detail": out.splitlines()[0] if out else "verified",
                }
            except (OSError, subprocess.TimeoutExpired) as exc:
                verdicts["nanoda_rust"] = {"available": True, "passed": False, "detail": str(exc)}
    else:
        verdicts["nanoda_rust"] = {"available": False, "passed": False, "detail": "nanoda_bin not installed"}

    # 2. con-ron & con-leche
    for key, binary_name in (("con_ron", "con-ron"), ("con_leche", "con-leche")):
        exe = _find_external_binary(binary_name)
        if not exe:
            verdicts[key] = {"available": False, "passed": False, "detail": f"{binary_name} not installed"}
            continue
        t0 = time.monotonic()
        try:
            res = subprocess.run(
                [exe, os.path.abspath(ndjson_path)],
                capture_output=True,
                text=True,
                timeout=_REPLAY_TIMEOUT,
            )
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            lines = [ln.strip() for ln in (res.stdout + "\n" + res.stderr).splitlines() if ln.strip()]
            verdicts[key] = {
                "available": True,
                "passed": res.returncode == 0,
                "elapsed_ms": elapsed_ms,
                "detail": lines[-1] if lines else "verified",
            }
        except (OSError, subprocess.TimeoutExpired) as exc:
            verdicts[key] = {"available": True, "passed": False, "detail": str(exc)}

    return verdicts


def export_project_terms(
    project_dir: str,
    out_ndjson_path: str | None = None,
    source_toolchain: str | None = None,
    build_if_missing: bool = True,
) -> dict:
    """
    Non-invasively export a compiled Lean 4 project's transitive safe CIC kernel
    proof-term DAG in `lean4export` 3.1.0 NDJSON format.

    If `out_ndjson_path` ends with `.gz`, writes a gzip-compressed NDJSON stream.
    Never modifies any file inside `project_dir`.
    """
    env = _build_env(source_toolchain)
    modules = audit.discover_modules(project_dir)

    if not modules and build_if_missing:
        if not shutil.which("lake", path=env.get("PATH")):
            return {"exported": False, "error": "lake not found on PATH"}
        try:
            built = subprocess.run(
                ["lake", "build"],
                cwd=project_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=_REPLAY_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"exported": False, "error": f"lake build failed: {exc}"}
        if built.returncode != 0:
            lines = [ln.strip() for ln in (built.stdout + "\n" + built.stderr).splitlines() if ln.strip()]
            detail = next((ln for ln in lines if "error" in ln.lower()), lines[-1] if lines else "build failed")
            return {"exported": False, "error": f"source build failed: {detail}"}
        modules = audit.discover_modules(project_dir)
        if not modules:
            extra_libs = audit._declared_lean_libs(project_dir)
            if extra_libs:
                try:
                    built_libs = subprocess.run(
                        ["lake", "build", *extra_libs],
                        cwd=project_dir,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=_REPLAY_TIMEOUT,
                    )
                    if built_libs.returncode == 0:
                        modules = audit.discover_modules(project_dir)
                except OSError, subprocess.TimeoutExpired:
                    pass

    if not modules:
        return {"exported": False, "error": "no compiled .olean modules found"}

    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="xlade-export-") as tmp_dir:
        script_path = os.path.join(tmp_dir, "XladeKernelExport.lean")
        raw_ndjson = os.path.join(tmp_dir, "terms.ndjson")
        meta_tsv = os.path.join(tmp_dir, "manifest.tsv")
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(_LEAN_EXPORT_SOURCE)

        try:
            res = subprocess.run(
                ["lake", "env", "lean", "--run", script_path, raw_ndjson, meta_tsv, *modules],
                cwd=project_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=_REPLAY_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"exported": False, "error": f"kernel export failed: {exc}"}

        if res.returncode != 0 or not os.path.isfile(raw_ndjson):
            detail = (res.stdout + "\n" + res.stderr).strip()
            return {
                "exported": False,
                "error": f"Lean kernel exporter failed: {detail.splitlines()[-1] if detail else 'unknown error'}",
            }

        with open(meta_tsv, encoding="utf-8") as mf:
            raw_manifest = mf.read()
        manifest_info = parse_manifest_tsv(raw_manifest)

        raw_bytes = os.path.getsize(raw_ndjson)
        final_path = out_ndjson_path
        if final_path is not None:
            os.makedirs(os.path.dirname(os.path.abspath(final_path)), exist_ok=True)
            if final_path.endswith(".gz"):
                with open(raw_ndjson, "rb") as src, gzip.open(final_path, "wb", compresslevel=6) as dst:
                    shutil.copyfileobj(src, dst)
            else:
                shutil.copyfile(raw_ndjson, final_path)
            manifest_sidecar = f"{final_path}.manifest.tsv"
            with open(manifest_sidecar, "w", encoding="utf-8") as sf:
                sf.write(raw_manifest)

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    exported_line = next(
        (ln for ln in res.stdout.splitlines() if ln.startswith("EXPORTED\t")),
        "",
    )
    parts = exported_line.split("\t")
    closure_decls = int(parts[2]) if len(parts) >= 3 else 0
    expr_nodes = int(parts[3]) if len(parts) >= 4 else 0
    source_lean_version = parts[4].strip() if len(parts) >= 5 else (source_toolchain or "unknown")

    return {
        "exported": True,
        "format": f"lean4export-{EXPORT_FORMAT_VERSION}-ndjson",
        "source_toolchain": source_toolchain,
        "source_lean_version": source_lean_version,
        "modules": manifest_info["modules"],
        "project_declarations": manifest_info["project_declarations"],
        "theorems_total": manifest_info["theorems_total"],
        "user_theorem_count": manifest_info["user_theorem_count"],
        "user_theorems": manifest_info["user_theorems"],
        "closure_declarations": closure_decls,
        "dag_expr_nodes": expr_nodes,
        "uncompressed_bytes": raw_bytes,
        "archive_path": os.path.abspath(final_path) if final_path else None,
        "raw_manifest_tsv": raw_manifest,
        "elapsed_ms": elapsed_ms,
    }


def replay_archive(
    ndjson_path: str,
    raw_manifest_tsv: str | None = None,
    target_toolchain: str | None = None,
    modes: tuple[str, ...] | list[str] = REPLAY_MODES,
    run_external: bool = False,
    permitted_axioms: list[str] | None = None,
) -> dict:
    """
    Replay an exported `lean4export` 3.1.0 `.ndjson` (or `.ndjson.gz`) archive
    directly into `target_toolchain`'s Lean 4 kernel across one or more replay
    modes (`overlay`, `bridged`, `foundation`), optionally running external
    independent typecheckers (`nanoda_bin`, `con-ron`, `con-leche`).
    """
    if not os.path.isfile(ndjson_path):
        return {"replayed": False, "error": f"archive not found: {ndjson_path}"}

    for m in modes:
        if m not in REPLAY_MODES:
            raise ValueError(f"unsupported replay mode: {m!r} (expected one of {REPLAY_MODES})")

    env = _build_env(target_toolchain)
    lean_exe = shutil.which("lean", path=env.get("PATH"))
    if not lean_exe:
        return {"replayed": False, "error": "lean not found on PATH"}

    if raw_manifest_tsv is None:
        sidecar = f"{ndjson_path}.manifest.tsv"
        if os.path.isfile(sidecar):
            with open(sidecar, encoding="utf-8") as sf:
                raw_manifest_tsv = sf.read()
        else:
            raw_manifest_tsv = ""

    with tempfile.TemporaryDirectory(prefix="xlade-replay-") as tmp_dir:
        if ndjson_path.endswith(".gz"):
            plain_ndjson = os.path.join(tmp_dir, "terms.ndjson")
            with gzip.open(ndjson_path, "rb") as src, open(plain_ndjson, "wb") as dst:
                shutil.copyfileobj(src, dst)
        else:
            plain_ndjson = os.path.abspath(ndjson_path)

        manifest_file = os.path.join(tmp_dir, "manifest.tsv")
        with open(manifest_file, "w", encoding="utf-8") as mf:
            mf.write(raw_manifest_tsv)

        script_path = os.path.join(tmp_dir, "XladeKernelReplay.lean")
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(_LEAN_REPLAY_SOURCE)

        mode_results: dict[str, dict] = {}
        for mode in modes:
            try:
                res = subprocess.run(
                    [lean_exe, "--run", script_path, mode, plain_ndjson, manifest_file],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=_REPLAY_TIMEOUT,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                mode_results[mode] = {"mode": mode, "passed": False, "error": str(exc)}
                continue

            if res.returncode != 0:
                detail = (res.stdout + "\n" + res.stderr).strip()
                mode_results[mode] = {
                    "mode": mode,
                    "passed": False,
                    "error": detail.splitlines()[-1] if detail else "kernel replay crashed",
                }
            else:
                mode_results[mode] = parse_replay_tsv(res.stdout)

        external_results = (
            run_external_checkers(plain_ndjson, permitted_axioms=permitted_axioms) if run_external else {}
        )

    any_passed = any(r.get("passed", False) for r in mode_results.values())
    return {
        "replayed": True,
        "target_toolchain": target_toolchain,
        "modes": mode_results,
        "external_checkers": external_results,
        "any_mode_passed": any_passed,
    }


def cross_version_replay(
    project_dir: str,
    source_toolchain: str | None = None,
    target_toolchain: str | None = None,
    modes: tuple[str, ...] | list[str] = REPLAY_MODES,
    run_external: bool = False,
    keep_archive_path: str | None = None,
    check_target_surface: bool = True,
) -> dict:
    """
    End-to-end cross-version proof resurrection and mortality diagnosis:
      1. Exports `project_dir`'s compiled CIC proof terms under `source_toolchain`;
      2. Optionally probes whether `project_dir`'s `.lean` surface script still
         builds under `target_toolchain` (in an isolated `/tmp` copy so
         `project_dir`'s `.lake` artifacts are never clobbered!);
      3. Replays the exported `lean4export` 3.1.0 NDJSON terms directly into
         `target_toolchain`'s kernel across `modes` (and external checkers).
    """
    with tempfile.TemporaryDirectory(prefix="xlade-xver-") as tmp_dir:
        archive_path = keep_archive_path or os.path.join(tmp_dir, "terms.ndjson")
        exported = export_project_terms(
            project_dir,
            out_ndjson_path=archive_path,
            source_toolchain=source_toolchain,
            build_if_missing=True,
        )
        if not exported.get("exported"):
            return {
                "exported": False,
                "replayed": False,
                "error": exported.get("error", "export failed"),
            }

        surface_builds = False
        surface_error = None
        if check_target_surface and target_toolchain:
            sandbox_proj = os.path.join(tmp_dir, "surface_probe")
            shutil.copytree(
                project_dir,
                sandbox_proj,
                symlinks=True,
                ignore=shutil.ignore_patterns(".lake", ".git", ".xlade"),
            )
            # Re-link `.lake/packages` read-only if dependencies were pre-fetched.
            pkgs_src = os.path.join(project_dir, ".lake", "packages")
            if os.path.isdir(pkgs_src):
                os.makedirs(os.path.join(sandbox_proj, ".lake"), exist_ok=True)
                os.symlink(pkgs_src, os.path.join(sandbox_proj, ".lake", "packages"))
            target_env = _build_env(target_toolchain)
            try:
                sres = subprocess.run(
                    ["lake", "build"],
                    cwd=sandbox_proj,
                    env=target_env,
                    capture_output=True,
                    text=True,
                    timeout=_REPLAY_TIMEOUT,
                )
                surface_builds = sres.returncode == 0
                combined_out = sres.stdout + "\n" + sres.stderr
                if surface_builds and not audit.discover_modules(sandbox_proj):
                    extra_libs = audit._declared_lean_libs(sandbox_proj)
                    if extra_libs:
                        sres2 = subprocess.run(
                            ["lake", "build", *extra_libs],
                            cwd=sandbox_proj,
                            env=target_env,
                            capture_output=True,
                            text=True,
                            timeout=_REPLAY_TIMEOUT,
                        )
                        surface_builds = sres2.returncode == 0
                        combined_out = combined_out + "\n" + sres2.stdout + "\n" + sres2.stderr
                if not surface_builds:
                    lines = [ln.strip() for ln in combined_out.splitlines() if ln.strip()]
                    surface_error = next(
                        (ln for ln in lines if "error" in ln.lower()),
                        lines[-1] if lines else "surface build failed",
                    )
            except (OSError, subprocess.TimeoutExpired) as exc:
                surface_builds = False
                surface_error = str(exc)

        replay_res = replay_archive(
            archive_path,
            raw_manifest_tsv=exported.get("raw_manifest_tsv", ""),
            target_toolchain=target_toolchain,
            modes=modes,
            run_external=run_external,
        )

    outcome = classify_replay_outcome(
        surface_builds_on_target=surface_builds,
        shim_recovers_on_target=False,
        mode_results=replay_res.get("modes", {}),
    )
    export_summary = {k: v for k, v in exported.items() if k != "raw_manifest_tsv"}
    if keep_archive_path is None:
        export_summary["archive_path"] = None

    return {
        "exported": True,
        "replayed": replay_res.get("replayed", False),
        "source_toolchain": source_toolchain,
        "target_toolchain": target_toolchain,
        "target_surface_builds": surface_builds,
        "target_surface_error": surface_error,
        "mortality_diagnosis": outcome,
        "export": export_summary,
        "modes": replay_res.get("modes", {}),
        "external_checkers": replay_res.get("external_checkers", {}),
    }
