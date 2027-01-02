import { useId, useState } from 'react';
import { useNavigate } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset } from '../assessments/types';
import { ConfirmDialog } from './controls';
import { REPORT_TYPES, allowedSections, sectionDef } from './catalog';
import { WARNING_KEY, analyse, defaultTitle, viewForType } from './labels';
import {
  defaultConfig,
  resetSections,
  selectedSections,
  setProgram,
  setType,
  toggleSection,
  validate,
} from './model';
import { rpPaths } from './paths';
import { StateBox } from './shared';
import type { ConfigIssue, Lang, ParticipantDetail, ReportConfig, ReportTypeId } from './types';
import { Num, Sel, an, rp, tstyles, useCtx, type Ctx } from './ui';

const FIELD_ID: Record<ConfigIssue['field'], string> = {
  type: 'rp-type',
  program: 'rp-prog',
  cohort: 'rp-coh',
  period: 'rp-per',
  title: 'rp-title',
  sections: 'rp-secs',
};

const Req = ({ ctx, required }: { ctx: Ctx; required: boolean }) => (
  <span className={`${rp.rq} ${required ? rp.r : rp.o}`}>
    {required ? <TIcon name="check" /> : null}
    {required ? ctx.t('req') : ctx.t('opt')}
  </span>
);

export function ConfigView({
  data,
  cfg,
  setCfg,
  invalidRef,
}: {
  data: AssessmentDataset;
  cfg: ReportConfig;
  setCfg: (next: ReportConfig) => void;
  /** A sample reference in the address that does not exist. Nothing is replaced silently. */
  invalidRef?: string;
}) {
  const ctx = useCtx(data);
  const { t, names } = ctx;
  const navigate = useNavigate();
  const a = analyse(data, cfg);
  const issues = validate(data, cfg);
  const [confirming, setConfirming] = useState(false);
  const [notice, setNotice] = useState('');
  const [tried, setTried] = useState(false);
  const errId = useId();

  const issueOf = (f: ConfigIssue['field']) => issues.find((i) => i.field === f);
  const err = (f: ConfigIssue['field']) => {
    const i = issueOf(f);
    // The unavailable-type explanation is the note under the type list, so it is not repeated as a field error.
    if (i?.code === 'type_unavailable') return null;
    return i ? (
      <span id={`${FIELD_ID[f]}-err`} className={rp.er} role="alert">
        <TIcon name="warn" />
        {t(`er_${i.code}`)}
      </span>
    ) : null;
  };
  const invalid = (f: ConfigIssue['field']) => !!issueOf(f);

  const go = (target: 'report' | 'document') => {
    if (issues.length) {
      setTried(true);
      document.getElementById(FIELD_ID[issues[0].field])?.focus();
      return;
    }
    void navigate(target === 'document' ? rpPaths.document : rpPaths[viewForType(cfg.type)]);
  };
  const def = REPORT_TYPES.find((r) => r.id === cfg.type)!;
  const sections = selectedSections(cfg);
  const allowed = allowedSections(cfg.type);
  const programs: [string, string][] = [
    ['all', t('cfg_none')],
    ...data.programs.map((p): [string, string] => [p.id, names.program(p.id)]),
  ];
  const cohorts: [string, string][] = [
    ['all', t('a_all_c')],
    ...a.cohorts.map((c): [string, string] => [c, names.cohort(c)]),
  ];
  const patch = (p: Partial<ReportConfig>) => setCfg({ ...cfg, ...p });
  const setPeriod = (p: Partial<ReportConfig['period']>) => patch({ period: { ...cfg.period, ...p } });

  const detail: [ParticipantDetail, string, string, boolean][] = [
    ['aggregate', 'pt_agg', 'pt_agg_d', false],
    ['pseudonymous', 'pt_ref', 'pt_ref_d', false],
    ['named_restricted', 'pt_nm', 'pt_nm_d', true],
  ];

  const previewDisabled = issues.length > 0;
  const actions = (
    <>
      <button
        type="button"
        className={`${tstyles.bt} ${tstyles.pr}`}
        aria-disabled={previewDisabled || undefined}
        aria-describedby={previewDisabled && tried ? errId : undefined}
        onClick={() => go('report')}
      >
        <TIcon name="eye" />
        {t('pvw')}
      </button>
      <small>{t('pvw_d')}</small>
      <button
        type="button"
        className={`${tstyles.bt} ${tstyles.gh}`}
        aria-disabled={previewDisabled || undefined}
        onClick={() => go('document')}
      >
        <TIcon name="book" />
        {t('mb_doc')}
      </button>
      <button type="button" className={`${tstyles.bt} ${tstyles.gh}`} onClick={() => setConfirming(true)}>
        <TIcon name="retry" />
        {t('rst')}
      </button>
    </>
  );

  const reset = () => {
    setConfirming(false);
    setTried(false);
    setCfg(defaultConfig(ctx.lang));
    setNotice(t('cfg_ok'));
  };

  return (
    <div className={rp.wrap}>
      {invalidRef ? <StateBox kind="er" title={t('inv_t')} body={t('inv_s', { ref: invalidRef })} /> : null}
      <p className={rp.mut}>{t('req_n')}</p>
      <div className={rp.cfg}>
        <div className={rp.cf1}>
          <fieldset className={`${tstyles.card} ${rp.pad} ${rp.fs}`} id="rp-type" tabIndex={-1}>
            <legend className={rp.h2}>
              {t('cf_a')} <Req ctx={ctx} required />
            </legend>
            <p className={rp.mut}>{t('cf_a_s')}</p>
            <div className={rp.types}>
              {REPORT_TYPES.map((r) => (
                <label
                  key={r.id}
                  className={`${rp.ty} ${cfg.type === r.id ? rp.on : ''} ${r.unavailable ? rp.un : ''}`}
                >
                  <input
                    type="radio"
                    name="rp-type"
                    value={r.id}
                    checked={cfg.type === r.id}
                    onChange={() => setCfg(setType(cfg, r.id as ReportTypeId))}
                    id={r.id === cfg.type ? 'rp-type-on' : undefined}
                  />
                  <span className={rp.ci}>
                    <TIcon name={r.icon} />
                  </span>
                  <span className={rp.tx}>
                    <b>{t(`ty_${r.id}`)}</b>
                    <small>{r.unavailable ? t('ty_un_d') : t(`td_${r.id}`)}</small>
                  </span>
                </label>
              ))}
            </div>
            {err('type')}
            {def.unavailable ? (
              <div id="rp-type-err" className={rp.un2} role="alert">
                <TIcon name="lock" />
                <div>
                  <b>{t('ai_u_t')}</b>
                  <p>{t('ai_u_s')}</p>
                </div>
              </div>
            ) : null}
          </fieldset>

          <section className={`${tstyles.card} ${rp.pad}`} aria-labelledby="rp-scope-h">
            <h2 id="rp-scope-h" className={rp.h2}>
              {t('cf_b')}
            </h2>
            <p className={rp.mut}>{t('cf_b_s')}</p>
            <div className={rp.grid}>
              <div className={`${rp.fld} ${invalid('program') ? rp.bad : ''}`}>
                <Sel
                  id="rp-prog"
                  label={
                    <>
                      {t('fl_prog')} <Req ctx={ctx} required={def.needsProgram} />
                    </>
                  }
                  value={cfg.programId}
                  onChange={(v) => setCfg(setProgram(data, cfg, v))}
                  options={programs}
                  required={def.needsProgram}
                  invalid={invalid('program')}
                  describedBy={invalid('program') ? 'rp-prog-err' : undefined}
                />
                {err('program')}
              </div>
              <div className={`${rp.fld} ${invalid('cohort') ? rp.bad : ''}`}>
                <Sel
                  id="rp-coh"
                  label={
                    <>
                      {t('fl_coh')} <Req ctx={ctx} required={false} />
                    </>
                  }
                  value={cfg.cohort}
                  onChange={(v) => patch({ cohort: v })}
                  options={cohorts}
                  invalid={invalid('cohort')}
                  describedBy={invalid('cohort') ? 'rp-coh-err' : undefined}
                />
                {err('cohort')}
              </div>
              <div className={`${rp.fld} ${invalid('period') ? rp.bad : ''}`}>
                <Sel
                  id="rp-per"
                  label={
                    <>
                      {t('fl_dp')} <Req ctx={ctx} required />
                    </>
                  }
                  value={cfg.period.preset}
                  onChange={(v) => setPeriod({ preset: v as ReportConfig['period']['preset'] })}
                  options={[
                    ['all', t('d_all')],
                    ['d90', t('d_90')],
                    ['h1', t('d_h1')],
                    ['h2', t('d_h2')],
                    ['custom', t('d_cu')],
                  ]}
                  invalid={invalid('period')}
                  describedBy={invalid('period') ? 'rp-per-err' : undefined}
                />
                {cfg.period.preset === 'custom' ? (
                  <div className={rp.dates}>
                    <label className={an.lb} htmlFor="rp-from">
                      {t('fl_from')}
                      <input
                        id="rp-from"
                        type="date"
                        className={rp.in}
                        value={cfg.period.from}
                        onChange={(e) => setPeriod({ from: e.target.value })}
                      />
                    </label>
                    <label className={an.lb} htmlFor="rp-to">
                      {t('fl_to')}
                      <input
                        id="rp-to"
                        type="date"
                        className={rp.in}
                        value={cfg.period.to}
                        onChange={(e) => setPeriod({ to: e.target.value })}
                      />
                    </label>
                  </div>
                ) : null}
                {err('period')}
              </div>
            </div>
          </section>

          <section className={`${tstyles.card} ${rp.pad}`} aria-labelledby="rp-det-h">
            <h2 id="rp-det-h" className={rp.h2}>
              {t('cf_c')}
            </h2>
            <div className={rp.grid}>
              <div className={`${rp.fld} ${rp.wide} ${invalid('title') ? rp.bad : ''}`}>
                <label className={an.lb} htmlFor="rp-title">
                  {t('fl_title')} <Req ctx={ctx} required />
                </label>
                <input
                  id="rp-title"
                  type="text"
                  className={rp.in}
                  value={cfg.title ?? ''}
                  placeholder={defaultTitle(ctx, cfg)}
                  aria-invalid={invalid('title') || undefined}
                  aria-describedby={`rp-title-h${invalid('title') ? ' rp-title-err' : ''}`}
                  onChange={(e) => patch({ title: e.target.value === '' ? null : e.target.value })}
                  onBlur={(e) => {
                    if (e.target.value.trim() === '' && cfg.title !== null && cfg.title !== '')
                      patch({ title: null });
                  }}
                />
                <small id="rp-title-h">{t('fl_title_h')}</small>
                {err('title')}
              </div>
              <Sel
                id="rp-lang"
                label={
                  <>
                    {t('fl_lang')} <Req ctx={ctx} required />
                  </>
                }
                value={cfg.language}
                onChange={(v) => patch({ language: v as Lang })}
                options={[
                  ['en', t('rl_en')],
                  ['ar', t('rl_ar')],
                ]}
              />
            </div>
            <fieldset className={rp.fs2}>
              <legend className={an.lb}>
                {t('fl_part')} <Req ctx={ctx} required={false} />
              </legend>
              <p className={rp.mut}>{t('pt_only')}</p>
              {detail.map(([id, label, desc, off]) => (
                <label key={id} className={`${rp.rd} ${off ? rp.un : ''}`}>
                  <input
                    type="radio"
                    name="rp-detail"
                    value={id}
                    checked={cfg.participantDetail === id}
                    disabled={off}
                    onChange={() => patch({ participantDetail: id })}
                  />
                  <span>
                    <b>
                      {off ? <TIcon name="lock" /> : null} {t(label)}
                    </b>
                    <small>{t(desc)}</small>
                  </span>
                </label>
              ))}
            </fieldset>
          </section>

          <fieldset
            className={`${tstyles.card} ${rp.pad} ${rp.fs}`}
            id="rp-secs"
            tabIndex={-1}
            aria-describedby={invalid('sections') ? 'rp-secs-err' : undefined}
          >
            <legend className={rp.h2}>{t('cf_d')}</legend>
            <p className={rp.mut}>{def.unavailable ? t('cf_d_na') : t('cf_d_s')}</p>
            <div className={rp.sa} hidden={def.unavailable}>
              <button
                type="button"
                className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
                onClick={() =>
                  setCfg({ ...cfg, selection: { ...cfg.selection, [cfg.type]: allowed.map((s) => s.id) } })
                }
              >
                {t('sec_all')}
              </button>
              <button
                type="button"
                className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
                onClick={() => setCfg(resetSections(cfg))}
              >
                {t('sec_def')}
              </button>
              <span className={rp.mut} role="status" aria-live="polite">
                {t('sec_cnt', { n: sections.length })}
              </span>
            </div>
            <div className={rp.secs} hidden={def.unavailable}>
              {allowed.map((s, i) => {
                const on = sections.includes(s.id);
                const locked = sectionDef(s.id).required;
                return (
                  <label key={s.id} className={`${rp.sc2} ${on ? rp.on : ''}`}>
                    <input
                      type="checkbox"
                      checked={on}
                      disabled={locked}
                      onChange={(e) => setCfg(toggleSection(cfg, s.id, e.target.checked))}
                    />
                    <span className={rp.tx}>
                      <b>
                        <span className={rp.sec}>{t('sec_n', { n: i + 1 })}</span> {t(`S_${s.id}`)}
                        {locked ? (
                          <span className={rp.lk}>
                            <TIcon name="lock" /> {t('sec_lk')}
                          </span>
                        ) : null}
                      </b>
                      <small>{t(`SD_${s.id}`)}</small>
                    </span>
                  </label>
                );
              })}
            </div>
            {err('sections')}
          </fieldset>
        </div>

        <aside className={rp.cf2} aria-label={t('dc_t')}>
          <section className={`${tstyles.card} ${rp.pad}`} aria-labelledby="rp-cov-h">
            <h2 id="rp-cov-h" className={rp.h2}>
              {t('dc_t')}
            </h2>
            <dl className={rp.dc}>
              {(
                [
                  ['dc_en', a.sum.enrolments, null],
                  ['dc_u', a.sum.unique, null],
                  ['dc_pre', a.sum.agg.withPre, a.sum.agg.n],
                  ['dc_post', a.sum.agg.withPost, a.sum.agg.n],
                  ['dc_pair', a.sum.agg.pairs, a.sum.agg.n],
                  ['dc_sk', a.cov.scored, a.cov.slots],
                ] as [string, number, number | null][]
              ).map(([k, v, of]) => (
                <div key={k}>
                  <dt>{t(k)}</dt>
                  <dd>
                    <b className={rp.num}>{v}</b>
                    {of === null ? null : (
                      <small>
                        {' '}
                        / <Num>{of}</Num>
                      </small>
                    )}
                  </dd>
                </div>
              ))}
            </dl>
            <h3 className={rp.h4}>{t('mw')}</h3>
            <ul className={rp.mw}>
              {a.warnings.length === 0 ? (
                <li>
                  <TIcon name="check" />
                  {t('mw_ok')}
                </li>
              ) : (
                a.warnings.map((w) => (
                  <li key={w.code} className={rp.warn}>
                    <TIcon name="warn" />
                    {t(WARNING_KEY[w.code], w.values)}
                  </li>
                ))
              )}
            </ul>
          </section>
          {tried && issues.length ? (
            <div id={errId} className={rp.ersBox} role="alert">
              <b>{t('er_sum')}</b>
              <ul>
                {issues.map((i) => (
                  <li key={`${i.field}${i.code}`}>{t(`er_${i.code}`)}</li>
                ))}
              </ul>
            </div>
          ) : null}
          <div className={`${tstyles.card} ${rp.pad} ${rp.act}`}>{actions}</div>
        </aside>
      </div>

      <div className={rp.bar} role="group" aria-label={t('mb_bar')}>
        <span>{t('sec_cnt', { n: sections.length })}</span>
        <button
          type="button"
          className={`${tstyles.bt} ${tstyles.pr} ${tstyles.sm}`}
          aria-disabled={previewDisabled || undefined}
          onClick={() => go('report')}
        >
          <TIcon name="eye" />
          {t('pvw')}
        </button>
      </div>
      <p className={rp.sr} role="status" aria-live="polite">
        {notice}
      </p>
      {confirming ? (
        <ConfirmDialog
          title={t('rst_t')}
          body={t('rst_s')}
          confirm={t('rst_ok')}
          cancel={t('cancel')}
          onConfirm={reset}
          onClose={() => setConfirming(false)}
        />
      ) : null}
    </div>
  );
}
