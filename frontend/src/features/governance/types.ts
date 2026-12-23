/**
 * Governance (Phase 12) types. DEVELOPMENT PREVIEW ONLY.
 * Every shape is PROPOSED by the design handoff; none is a backend contract. Bilingual fixture text is `[en, ar]`.
 */
export type Lang = 'en' | 'ar';
/** Bilingual text pair, English first. */
export type Bi = readonly [string, string];

export type GovView = 'overview' | 'data' | 'privacy' | 'access' | 'model' | 'audit' | 'policy';

/** The ten approved interface states. */
export type GovSim =
  | 'ready'
  | 'loading'
  | 'empty'
  | 'error'
  | 'noresults'
  | 'insufficient'
  | 'partial'
  | 'restricted'
  | 'unavailable'
  | 'pending';

/** Nine status words. None of them means certified, compliant, secure or approved. */
export type StatusKey =
  | 'available'
  | 'proposed'
  | 'pending'
  | 'review'
  | 'reviewed'
  | 'attention'
  | 'unavailable'
  | 'notconf'
  | 'na';
/** Five kinds of information. */
export type KindKey = 'avail' | 'ill' | 'pend' | 'prop' | 'unav';
export type SensKey = 'pub' | 'int' | 'cnf' | 'rst';
export type PiKey = 'pseudo' | 'linked' | 'no' | 'unk';
/** Permission levels: No access, Aggregate view, View, Prepare, Review, Not configured. */
export type LevelKey = 'x' | 'a' | 'v' | 'e' | 'r' | 'n';
export type DecisionKind = 'approve' | 'defer' | 'reject';

export interface DatasetRec {
  id: string;
  cat: 'program' | 'participant' | 'enrol' | 'assess' | 'skills' | 'system';
  n: number;
  unit: 'rec' | 'par' | 'slot' | 'batch';
  src: string[];
  st: StatusKey;
  cons: string[];
  sens: SensKey;
  nm: Bi;
  ds: Bi;
}
export interface ImportBatch {
  id: string;
  rows: number;
  ok: number;
  flag: number;
  dt: string;
  st: StatusKey;
  tg: Bi;
}
export interface Finding {
  id: string;
  ds: string;
  st: StatusKey;
  ti: Bi;
  de: Bi;
}
export interface PrivacyCategory {
  id: string;
  nm: Bi;
  ex: Bi;
  sens: SensKey | null;
  pi: PiKey;
  st: StatusKey;
  nt: Bi;
}
export interface RetentionRule {
  id: string;
  c: string;
  opt: number[];
}
export interface RoleRec {
  id: string;
  nm: Bi;
  ds: Bi;
  sc: 'inst' | 'prog' | 'coh' | 'agg';
  pl: 'opt' | 'yes' | 'no';
  n: string;
}
export type PermGroup = 'mod' | 'gov' | 'par' | 'rep';
export interface PermRec {
  id: string;
  g: PermGroup;
  nm: Bi;
  /** One level letter per role, in ROLES order. */
  lv: string;
}
export interface LaneRec {
  id: string;
  ic: string;
  st: StatusKey;
  nm: Bi;
  ds: Bi;
  ov: Bi;
}
export interface ModelRec {
  id: string;
  lane: string;
  nm: Bi;
}
export interface ReadinessRec {
  id: string;
  st: StatusKey;
  ti: Bi;
  de: Bi;
}
/** `[id, en, ar, module]`. */
export type EventCat = readonly [string, string, string, string];

export interface AuditEvent {
  id: string;
  ts: string;
  cat: string;
  mod: string;
  act: number;
  ac: string;
  ar: string;
  ti: Bi;
  tg: string;
  st: StatusKey;
  part: boolean;
  missingActor: boolean;
}
export interface PolicyRec {
  id: string;
  cat: string;
  nm: Bi;
  st: StatusKey;
  ds: Bi;
  ev: string[];
  dep: string[];
}
export interface ReviewItem {
  id: string;
  kd: string;
  ref: string;
  v: GovView;
  st: StatusKey;
  ti: Bi;
}
export interface PreviewItem {
  id: string;
  ti: Bi;
  st: StatusKey;
}
export interface RequestType {
  id: string;
  nm: Bi;
  st: StatusKey;
}

/** Local, reversible, non-persistent record of a simulated review action. Never changes a status or a decision. */
export interface Simulated {
  d: DecisionKind;
  note: string;
}

export interface Drawer {
  type: 'ds' | 'pc' | 'ev' | 'role' | 'perm' | 'pol' | 'rv' | 'mdl';
  id: string;
}
