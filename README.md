<p align="center">
  <img src="assets/branding/qisha-logo.png" alt="QISHA (قِسْها), approved project logo" width="296">
</p>

<h1 align="center">QISHA — AI Training Intelligence (قِسْها)</h1>

<p align="center"><strong>Measure learning. Understand skill gaps. Improve training decisions.</strong></p>

<p align="center">
  <img src="assets/readme/qisha-hero.png" alt="QISHA design illustration. A synthetic comparable assessment moves from 40% to 65%, a change of 25 percentage points. The 80% target is 15 points away." width="980">
</p>

<p align="center">
  <code>Design accepted with conditions</code> · <code>Pre-implementation</code> · <code>Human-in-the-loop</code> · <code>Arabic / English designed</code>
</p>

<p lang="ar" dir="rtl" align="right">
  قِسْها منصة مقترحة تساعد مؤسسات التدريب على قياس التعلّم، وفهم فجوات المهارات، ومراجعة الأدلة قبل اتخاذ قرارات التحسين.
</p>

<p align="center">
  <a href="#overview">Overview</a> · <a href="#project-documents">Documents</a> · <a href="#human-in-the-loop">Human review</a> · <a href="#capabilities">Capabilities</a> · <a href="#architecture">Architecture</a> · <a href="#getting-started">Getting started</a> · <a href="#how-we-build">How we build</a>
</p>

## Overview

Attendance and completion describe participation. Training teams still need evidence to tell whether people learned, which skills need more work, and whether a follow-up action helped. This becomes harder when rosters, scores, target definitions, and feedback live in separate files or use inconsistent measures.

QISHA is a proposed web platform for universities, vocational and professional training providers, NGOs and development programs, and workplace training teams. It is designed for program managers and monitoring and evaluation teams, trainers, trainees, and authorized reviewers. Gaza and Palestine are the initial design context. Institutional field validation, a confirmed partner, and a real institutional dataset are still pending.

| Training Intelligence Engine | Skill Passport | Corrective action |
| --- | --- | --- |
| Uses defined rules and linked evidence to show valid pre/post change, target gaps, and coverage. Withholds comparisons when evidence is inadequate. | Keeps a private, program-scoped record of skill evidence, review, and corrections. It has no certification function. | Lets an authorized reviewer act on a finding, record the rationale, assign follow-up, and revisit the outcome. |

## Project Documents

| Document | Format |
| --- | --- |
| Project concept and problem | [Markdown](project-overview/QISHA_Concept_and_Problem.md) · [PDF](project-overview/QISHA_Concept_and_Problem.pdf) |
| Instructor presentation | [PowerPoint](project-overview/QISHA_Project_Presentation.pptx) |

## Human-in-the-loop

<p align="center">
  <img src="assets/readme/qisha-workflow.png" alt="Six-step design workflow. Define goals and gather data, validate inputs, measure eligible outcomes, route the draft to a human reviewer, record an authorized action, then follow up." width="980">
</p>

1. **Define and collect.** Agree on skills, instruments and goals. Bring in the roster and assessment evidence.
2. **Validate and measure.** Check data before pairing comparable results. Keep coverage, target gaps and evidence provenance visible.
3. **Review and act.** The engine provides evidence and drafts for consideration. An authorized person can accept, change or reject a draft and decide on a follow-up action. The institution retains decision authority, including eligibility and certification.

The hero uses synthetic values for a comparable assessment on the same scale. The move from 40% to 65% is **+25 percentage points**, with **15 percentage points** remaining to the 80% target. The example illustrates observed improvement. Causal attribution would need separate evidence.

## Capabilities

<p align="center">
  <img src="assets/readme/qisha-capabilities.png" alt="Designed capability groups. Programs and cohorts, safe import, measurement, feedback triage, review and follow-up, decision reports, private skill records, and later internal collection." width="980">
</p>

| Designed capability | Intended use |
| --- | --- |
| Programs and cohorts | Manage scoped access, programs, cohorts and rosters. Define skills, instruments and targets before measuring. |
| Safe import and quality | Validate allowed fields and evidence before it feeds reports. Surface incomplete or invalid inputs for review. |
| Deterministic measurement | Calculate comparable improvement, gaps and coverage from eligible evidence. |
| Feedback and evidence review | Triage feedback manually, review evidence and draft findings, and record human decisions. |
| Actions and reporting | Record corrective actions and a follow-up. Prepare scoped decision reports with their supporting evidence. |
| Private Skill Passport | Review skill evidence within one program and support correction requests. |
| Full MVP additions | Add internal assessments and surveys after the import-first slice. Aggregate export remains separately gated. |

**Future AI research.** Arabic/English feedback classification is a conditional proposal. Manual triage is the designed baseline. Formal withdrawal research (T01) is separate from the product. A distinct institution-specific proposal (T04) depends on representative, authorized evidence and is deferred. Model training, evaluation and deployment are outside the current authorization.

## Architecture

| Layer | Design direction |
| --- | --- |
| Web experience | Arabic and English browser experience, with role- and program-scoped views. |
| Application | API-based modular monolith for program administration, import and validation, measurement, review, and reporting. |
| Data and jobs | Versioned evidence and scoped persistence. Database and background processing choices remain open. |
| Engineering | The full-stack developer will select frontend, backend, database, worker and testing tools in W05. Hosting and deployment remain deferred. |

The measurement engine is deterministic. Any NLP or predictive research follows a separate authorization and evaluation path.

## Getting Started

The repository currently contains the engineering foundation. Application implementation has not started and the **161 specified runtime acceptance scenarios have not run**. There is no app to install or launch.

With authorized repository access, inspect a local checkout and run the existing bootstrap checks from its root (Git and Python 3 required).

```sh
git status --short
python3 infra/check_repository_foundation.py
python3 infra/check_tracked_credentials.py
```

These checks cover tracked-path policy and selected credential patterns. The owner previously reported three green bootstrap CI runs. Application, comprehensive security and deployment verification are separate.

| Directory | Current purpose |
| --- | --- |
| `frontend/` | Placeholder for the web application |
| `backend/` | Placeholder for the API and domain modules |
| `ai/` | Placeholder for separately authorized AI source |
| `infra/` | Local repository checks and engineering infrastructure |
| `tests/` | Placeholder for application test suites |
| `.github/` | Repository checks and pull request conventions |

## How We Build

<p align="center">
  <img src="assets/readme/qisha-engineering-workflow.png" alt="Engineering sequence. Explore, specify, write tests, implement, verify, refactor, then obtain independent specialist review through a scoped pull request." width="980">
</p>

Start with a scoped specification and acceptance tests. Use AI-assisted development (vibe coding) within that scope, review generated changes and evidence, and submit a focused pull request for independent specialist review under [the engineering operating model](ENGINEERING.md). The historical workflow illustration predates this operating model. Keep private specifications and real training records outside Git.

**Team responsibilities.** The three team roles are Full Stack, NLP and ML. Within the team, Ahmed handles product ownership, DevOps and QA.

| Milestone | Status and scope |
| --- | --- |
| **W01–W03** | Complete in prior research and design scope. |
| **W04** | Design v1.3.3 accepted with conditions. Implementation remains pending. |
| **W05** | Foundation planning and technology selection pending. |
| **S1** | Planned walking skeleton with a narrow synthetic import and measurement flow. |
| **S2** | Planned import-first loop with review, corrective action, follow-up, reporting and private Skill Passport. |
| **S3** | Planned full MVP scope, adding internal assessments and surveys and gated aggregate export. |
| **S4** | Planned security, reliability, recovery and owner review before pilot readiness. |
