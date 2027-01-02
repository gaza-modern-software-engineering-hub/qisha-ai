/**
 * The only place where the Skill Passport reaches into another feature's UI, CSS, routes or names helper.
 * Everything else imports from here (or from `components/`), so a later move to `components/ui` touches one file.
 */
export { Hero, StateBox, tipAttr, useTooltip } from '../training/ui';
export { styles as an, tstyles } from '../analytics/ui';
export { useCenterActive, useNames } from '../assessments/ui';
export { paths as assessmentPaths } from '../assessments/paths';
export { paths as trainingPaths } from '../training/paths';
