/**
 * The only place where AI Insights reaches into another feature's UI or CSS. Everything else in this module imports
 * from here (or from `components/`), so a later move of these pieces to `components/ui` touches one file.
 */
export { Hero, Skeleton, StateBox } from '../training/ui';
export { styles as an, tipAttr, tstyles, useAnNames } from '../analytics/ui';
export { styles as astyles, useCenterActive } from '../assessments/ui';
