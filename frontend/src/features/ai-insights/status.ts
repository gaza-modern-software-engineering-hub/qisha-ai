import type { AiSim, ComponentKey, GateKey, GateTarget, StatusKind } from './types';

/** Baseline status of each component. Nothing is trained, validated, deployed or integrated. */
const BASE: Record<ComponentKey, StatusKind> = {
  pred: 'notconf',
  nlp: 'awaitdata',
  expl: 'preview',
  recs: 'preview',
  adapt: 'notconf',
};

/** Status shown for a component in the current preview state. Model states change status, never fabricate output. */
export function componentStatus(sim: AiSim, k: ComponentKey): StatusKind {
  if (sim === 'modelunavail') return k === 'adapt' ? BASE[k] : 'unavail';
  if (sim === 'awaitval' && (k === 'pred' || k === 'nlp')) return 'eval';
  if (sim === 'insufficient' && (k === 'pred' || k === 'nlp')) return 'awaitdata';
  if (sim === 'explunavail' && k === 'expl') return 'unavail';
  return BASE[k];
}

/** Which gate (if any) replaces a capability's output in the current preview state. */
export function gateFor(sim: AiSim, target: GateTarget): GateKey | null {
  if (sim === 'modelunavail') return 'g_mu';
  if (sim === 'insufficient' && (target === 'pred' || target === 'nlp' || target === 'explain'))
    return 'g_ins';
  if (sim === 'awaitval' && (target === 'pred' || target === 'nlp' || target === 'explain')) return 'g_av';
  if (sim === 'explunavail' && target === 'explain') return 'g_eu';
  return null;
}

export const GATE_ICON: Record<GateKey, string> = {
  g_mu: 'slash',
  g_ins: 'dash2',
  g_av: 'hour',
  g_eu: 'slash',
};

/** No component has documented evidence of being trained, validated, deployed or integrated. */
export const VERIFIED_COMPONENTS = 0;
export const TOTAL_COMPONENTS = 5;
