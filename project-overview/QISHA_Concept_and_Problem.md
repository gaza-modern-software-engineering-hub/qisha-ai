# QISHA — AI Training Intelligence

> Measure learning, understand skill gaps, and improve training decisions.

**Design accepted with conditions. Application implementation has yet to begin.**

## Concept

QISHA is a proposed web platform for training and education providers. It helps program teams connect assessments, learner feedback and follow-up to the evidence behind their decisions. Its two main features are the Training Intelligence Engine, which applies transparent measurement rules, and the Skill Passport, which gives each trainee a private, reviewed record within a program.

## Problem and intended users

Attendance and completion show participation. Decisions about learning also need comparable assessments, a defined skill target and visibility into missing evidence. When rosters, scores and feedback sit in separate files, program staff may struggle to match records, explain progress or check whether a follow-up action addressed a gap.

The intended users are program managers and monitoring and evaluation teams, trainers, trainees, and authorized reviewers in universities, vocational and professional training centers, NGOs and workplace training teams. Gaza and Palestine motivate the initial design. The problem remains a hypothesis for field validation, with no confirmed institutional partner or real institutional dataset.

## Proposed workflow

1. **Set the learning goal.** Define the program, cohort, roster, skills, assessment instruments and targets.
2. **Collect and validate evidence.** Import roster and assessment files, resolve validation issues, and check whether pre- and post-training evidence can be compared.
3. **Review results and act.** Inspect the evidence behind changes and gaps, record a corrective action, and check its progress.

## Two features at the center of the design

- **Training Intelligence Engine.** Compares valid pre- and post-training evidence under defined rules, shows change and target gap, and lets authorized reviewers inspect coverage, exclusions and source evidence.
- **Skill Passport.** A private, program-scoped record of measured skills, supporting evidence, and human review and corrections. It carries no certificate or cross-program credential.

**Synthetic illustration.** Comparable scores move from 40% to 65%, an increase of 25 percentage points. The gap to an 80% target is 15 percentage points. This is a descriptive example.

## Scope and safeguards

The initial import-first work starts with a thin end-to-end workflow. The full initial slice adds independent evidence review, corrective action and follow-up, reports, manual feedback triage, and the private Skill Passport. The full MVP design adds in-product assessments and surveys. Aggregate export is conditional on independent authorization and disclosure controls.

The design restricts access to authorized roles and the relevant program. Reviewers inspect evidence and decide whether corrections or follow-up are warranted. Institutions retain authority over final decisions. Individual skill prediction, ranking, automatic certification and automatic intervention are outside the operational scope.

Manual feedback triage is the baseline. Arabic and English feedback classification is a separate future NLP proposal with approval and evaluation gates. An offline formal-withdrawal study is a separate proposal and has no product decision role. A local predictive research idea requires institutional evidence and approvals. These research directions carry no authorization for model training or activation.

## Value to test and status

A shared, traceable workflow could reduce spreadsheet reconciliation, make results easier to explain, and give teams clearer evidence for follow-up. These are hypotheses. A future authorized evaluation could compare reconciliation time, the share of results with traceable evidence, and completion of recorded follow-up actions.

W01–W03 completed their research and requirements scope. W04 v1.3.3 was accepted at the design level with conditions. W05 planning and technology selection are pending. Application implementation has yet to begin, and all 161 specified runtime acceptance scenarios remain unrun. There is no pilot or production deployment.

Confirm the measurement and access assumptions with training teams, settle the implementation plan and technology choices, and authorize work before starting the first import-first slice with synthetic data. The planned sequence is the thin end-to-end workflow (S1), the initial import-first slice (S2), full MVP scope (S3), then pilot-readiness checks (S4). Institutional data use and any pilot require separate approval.

## ملخص بالعربية

<div dir="rtl" lang="ar">

قِسْها منصة ويب مقترحة لمؤسسات التعليم والتدريب. تساعد فرق البرامج على مقارنة نتائج التقييم قبل التدريب وبعده عند توافر أدلة قابلة للمقارنة، وتوضح مقدار التحسن والفجوة عن الهدف ومدى اكتمال الأدلة. ويتيح سجل المهارات الخاص بكل برنامج مراجعة الأدلة وتصحيحها، وتبقى القرارات النهائية بيد المؤسسة. اعتُمد التصميم بشروط، ولم يبدأ تنفيذ التطبيق. فرز التعليقات يدوي ضمن النطاق الأساسي، أما التصنيف الآلي فهو مسار بحثي مستقبلي مشروط.

</div>
