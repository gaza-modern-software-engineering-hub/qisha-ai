/* Governance vocabulary from the approved handoff (bilingual pairs, English first). Status words never mean certified,
   compliant, secure or approved. Icons are TIcon names; where the handoff drew its own glyph the closest TIcon is used. */
import type { Bi, GovView, KindKey, LevelKey, PiKey, StatusKey } from '../types';

export const STATUS_LABEL: Record<StatusKey, Bi> = {
  available: ['Available', 'متاح'],
  proposed: ['Proposed', 'مقترح'],
  pending: ['Pending confirmation', 'بانتظار التأكيد'],
  review: ['Under review', 'قيد المراجعة'],
  reviewed: ['Reviewed', 'تمت المراجعة'],
  attention: ['Requires attention', 'يتطلب انتباهًا'],
  unavailable: ['Unavailable', 'غير متاح'],
  notconf: ['Not configured', 'غير مهيأ'],
  na: ['Not applicable', 'لا ينطبق'],
};
export const STATUS_DESC: Record<StatusKey, Bi> = {
  available: [
    'Information exists in the prototype data and can be read. It is not a claim of verification.',
    'المعلومة موجودة في بيانات النموذج ويمكن قراءتها. وهذا ليس ادعاء تحقق.',
  ],
  proposed: [
    'A control or rule suggested by the design. It is not active and not approved.',
    'ضابط أو قاعدة يقترحها التصميم. غير مفعّل وغير معتمد.',
  ],
  pending: [
    'Waiting for an owner, policy or backend decision before it can be defined.',
    'بانتظار قرار من المالك أو السياسة أو الخلفية قبل تعريفه.',
  ],
  review: [
    'A person is expected to look at it. Nothing has been decided.',
    'يُتوقع أن يطّلع عليه شخص. لم يُتخذ أي قرار.',
  ],
  reviewed: [
    'A person looked at it in this illustration. It does not mean certified, validated or compliant.',
    'اطّلع عليه شخص في هذا التوضيح. لا يعني أنه معتمد أو مُتحقَّق منه أو مطابق.',
  ],
  attention: ['Something is missing or needs a human decision soon.', 'هناك نقص أو قرار بشري مطلوب قريبًا.'],
  unavailable: [
    'The capability does not exist yet. Nothing is simulated in its place.',
    'القدرة غير موجودة بعد. لا شيء يُحاكى بدلًا عنها.',
  ],
  notconf: [
    'The feature could exist but has not been set up or defined.',
    'قد تتوفر الميزة لكنها لم تُهيأ أو تُعرَّف.',
  ],
  na: ['Does not apply in this context.', 'لا ينطبق في هذا السياق.'],
};
export const STATUS_ICON: Record<StatusKey, string> = {
  available: 'check',
  proposed: 'flag',
  pending: 'clock',
  review: 'eye',
  reviewed: 'check2',
  attention: 'warn',
  unavailable: 'lock',
  notconf: 'gear',
  na: 'minus',
};

export const KIND_LABEL: Record<KindKey, Bi> = {
  avail: ['Available information', 'معلومات متاحة'],
  ill: ['Illustrative', 'توضيحي'],
  pend: ['Pending verification', 'بانتظار التحقق'],
  prop: ['Proposed control', 'ضابط مقترح'],
  unav: ['Unavailable functionality', 'وظيفة غير متاحة'],
};
export const KIND_DESC: Record<KindKey, Bi> = {
  avail: ['Taken from the synthetic dataset.', 'مأخوذة من مجموعة البيانات الاصطناعية.'],
  ill: ['Invented to show the layout. Not real.', 'مخترعة لإظهار التصميم. غير حقيقية.'],
  pend: [
    'Cannot be confirmed until an owner or backend decision.',
    'لا يمكن تأكيدها قبل قرار المالك أو الخلفية.',
  ],
  prop: ['A suggested control. Not active.', 'ضابط مقترح. غير مفعّل.'],
  unav: ['Does not exist. Not simulated.', 'غير موجودة. غير محاكاة.'],
};
export const KIND_ICON: Record<KindKey, string> = {
  avail: 'info',
  ill: 'flask',
  pend: 'clock',
  prop: 'flag',
  unav: 'lock',
};

export const LEVEL_KEYS: LevelKey[] = ['x', 'a', 'v', 'e', 'r', 'n'];
export const LEVEL_LABEL: Record<LevelKey, Bi> = {
  x: ['No access', 'لا وصول'],
  a: ['Aggregate view', 'عرض مجمّع'],
  v: ['View', 'عرض'],
  e: ['Prepare', 'إعداد'],
  r: ['Review', 'مراجعة'],
  n: ['Not configured', 'غير مهيأ'],
};
export const LEVEL_DESC: Record<LevelKey, Bi> = {
  x: ['The role cannot see or use this.', 'لا يستطيع الدور رؤية هذا أو استخدامه.'],
  a: [
    'Sees totals and averages only. No participant rows.',
    'يرى المجاميع والمتوسطات فقط. بلا صفوف مشاركين.',
  ],
  v: ['Can read within its data scope.', 'يمكنه القراءة ضمن نطاق بياناته.'],
  e: [
    'Can prepare or propose. Changes still need a review.',
    'يمكنه الإعداد أو الاقتراح. وتحتاج التغييرات إلى مراجعة.',
  ],
  r: ['Can review and record a decision for this area.', 'يمكنه المراجعة وتسجيل قرار لهذا المجال.'],
  n: ['No decision has been made. Treated as no access.', 'لم يُتخذ قرار. تُعامل كعدم وصول.'],
};
export const LEVEL_ICON: Record<LevelKey, string> = {
  x: 'minus',
  a: 'cols',
  v: 'eye',
  e: 'edit',
  r: 'check2',
  n: 'gear',
};

export const PI_LABEL: Record<PiKey, Bi> = {
  pseudo: ['Pseudonymous', 'مستعار'],
  linked: ['Personal when linked', 'شخصي عند الربط'],
  no: ['No participant detail', 'بلا تفاصيل مشاركين'],
  unk: ['Not decided', 'لم يُحدد'],
};
export const SENS_ICON = { pub: 'eye', int: 'layers', cnf: 'lock', rst: 'lock' } as const;

export const EVENT_ACTION: readonly Bi[] = [
  ['Checked', 'فُحص'],
  ['Flagged', 'عُلِّم'],
  ['Prepared', 'أُعدّ'],
  ['Reviewed', 'روجع'],
  ['Deferred', 'أُجّل'],
  ['Noted', 'دُوّن'],
];

export const DATA_CATEGORY: Record<string, Bi> = {
  program: ['Programs', 'البرامج'],
  participant: ['Participants', 'المشاركون'],
  enrol: ['Enrolments', 'التسجيلات'],
  assess: ['Assessments', 'التقييمات'],
  skills: ['Skills', 'المهارات'],
  system: ['Import history', 'سجل الاستيراد'],
};
export const UNIT: Record<string, Bi> = {
  rec: ['records', 'سجلات'],
  par: ['participants', 'مشاركون'],
  slot: ['skill slots', 'خانات مهارة'],
  batch: ['batches', 'دفعات'],
};
export const COMPLETENESS_BASIS: Record<string, Bi> = {
  'DS-01': ['name, status, start date, end date per program', 'اسم البرنامج وحالته وتاريخ البدء والانتهاء'],
  'DS-02': ['name and program link per cohort', 'اسم الدفعة وربطها بالبرنامج'],
  'DS-03': ['pseudonymous reference per participant', 'المرجع المستعار لكل مشارك'],
  'DS-04': ['pre score, post score and progress per enrolment', 'الدرجة القبلية والبعدية والتقدم لكل تسجيل'],
  'DS-05': ['score recorded among all assessment records', 'وجود الدرجة بين كل سجلات التقييم'],
  'DS-06': ['skill slots that hold any score', 'خانات المهارات التي تحمل درجة'],
};

export const MODULE_NAME: Record<string, Bi> = {
  ai: ['AI Insights', 'رؤى الذكاء الاصطناعي'],
  analytics: ['Analytics', 'التحليلات'],
  assessments: ['Assessments', 'التقييمات'],
  governance: ['Governance', 'الحوكمة'],
  import: ['Data Import', 'استيراد البيانات'],
  participants: ['Participants', 'المشاركون'],
  passport: ['Skill Passport', 'جواز المهارات'],
  programs: ['Training Programs', 'البرامج التدريبية'],
  reports: ['Reports', 'التقارير'],
};

export interface AreaRec {
  v: Exclude<GovView, 'overview'>;
  ic: string;
  st: StatusKey;
  kd: [KindKey, KindKey];
  nm: Bi;
  ds: Bi;
}
export const AREAS: AreaRec[] = [
  {
    v: 'data',
    ic: 'db',
    st: 'attention',
    kd: ['avail', 'pend'],
    nm: ['Data governance and quality', 'حوكمة البيانات وجودتها'],
    ds: [
      'Where training data comes from, what is missing and what needs review.',
      'مصدر بيانات التدريب وما ينقصها وما يحتاج إلى مراجعة.',
    ],
  },
  {
    v: 'privacy',
    ic: 'shield',
    st: 'proposed',
    kd: ['prop', 'pend'],
    nm: ['Privacy and data protection', 'الخصوصية وحماية البيانات'],
    ds: [
      'Data categories, personal information handling and proposed retention.',
      'فئات البيانات ومعالجة المعلومات الشخصية والاحتفاظ المقترح.',
    ],
  },
  {
    v: 'access',
    ic: 'key',
    st: 'proposed',
    kd: ['prop', 'ill'],
    nm: ['Roles and access', 'الأدوار والوصول'],
    ds: ['Proposed roles and least-privilege permissions.', 'أدوار مقترحة وصلاحيات بأقل امتياز.'],
  },
  {
    v: 'model',
    ic: 'spark',
    st: 'notconf',
    kd: ['unav', 'prop'],
    nm: ['AI and model governance', 'حوكمة الذكاء الاصطناعي والنماذج'],
    ds: [
      'What is not configured and which human checks would apply.',
      'ما هو غير مهيأ وأي فحوص بشرية ستُطبَّق.',
    ],
  },
  {
    v: 'audit',
    ic: 'history',
    st: 'proposed',
    kd: ['ill', 'unav'],
    nm: ['Audit trail and activity', 'سجل التدقيق والنشاط'],
    ds: [
      'Illustrative records showing how accountability could look.',
      'سجلات توضيحية تُظهر شكل المساءلة المحتمل.',
    ],
  },
  {
    v: 'policy',
    ic: 'doc',
    st: 'pending',
    kd: ['prop', 'pend'],
    nm: ['Policies and human oversight', 'السياسات والإشراف البشري'],
    ds: ['Proposed policy drafts and the review queue.', 'مسودات سياسات مقترحة وقائمة المراجعة.'],
  },
];

/** Hero heading per view: [en first, en second, ar first, ar second]. */
export const HERO: Record<GovView, readonly [string, string, string, string]> = {
  overview: ['Governance,', 'made understandable', 'الحوكمة،', 'بوضوح يسهل فهمه'],
  data: ['Data governance,', 'where data comes from', 'حوكمة البيانات،', 'من أين تأتي البيانات'],
  privacy: ['Privacy and protection,', 'as proposals', 'الخصوصية والحماية،', 'كمقترحات'],
  access: ['Roles and access,', 'least privilege first', 'الأدوار والوصول،', 'أقل امتياز أولًا'],
  model: ['AI and models,', 'with people in charge', 'الذكاء والنماذج،', 'والبشر في موقع المسؤولية'],
  audit: ['Audit trail,', 'illustrative records', 'سجل التدقيق،', 'سجلات توضيحية'],
  policy: ['Policies and oversight,', 'owned by people', 'السياسات والإشراف،', 'بمسؤولية بشرية'],
};

export const HUMAN_WORKFLOW: readonly (readonly [string, string, StatusKey])[] = [
  ['Draft prepared by a Training Manager', 'يُعدّ مدير التدريب المسودة', 'proposed'],
  ['Evidence attached', 'إرفاق الأدلة', 'proposed'],
  ['Reviewer approves, defers or rejects', 'يوافق المراجع أو يؤجل أو يرفض', 'proposed'],
  ['Administrator confirms', 'يؤكد المسؤول', 'proposed'],
  ['Decision recorded with reason', 'تسجيل القرار مع السبب', 'unavailable'],
];

/** Pseudonymous references offered by the simulated request form (synthetic). */
export const SIM_REFERENCES = ['P-1001', 'P-1004', 'P-1009', 'P-1013', 'P-1020'] as const;

export const MODEL_LANES: readonly [string, string, string][] = [
  ['all', 'a_all', ''],
  ['pred', 'ln_p', ''],
  ['nlp', '', 'NLP'],
  ['expl', 'ln_e', ''],
  ['rule', 'ln_r', ''],
];
