import { useState } from 'react';
import { useSearchParams } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset } from '../assessments/types';
import { ParticipantBar, Sel } from './controls';
import { buildPassport, type EnrolmentEvidence, type EvidenceStatus } from './model';
import {
  ChartAxis,
  ComparisonRow,
  ctxScope,
  ctxText,
  ctxValue,
  sourceDates,
  sourceIds,
  timePoints,
  TimeLanes,
} from './parts';
import { StateBox, an, tstyles, useNames } from './shared';
import {
  DateRange,
  DifferenceChip,
  EvidenceBadge,
  Ltr,
  MissingCell,
  ResponsiveTable,
  ViewToggle,
  sp,
  useSp,
  type Column,
} from './ui';
import type { SkillSlot } from './model';

function enrolmentStatus(e: EnrolmentEvidence): EvidenceStatus {
  const pairs = e.slots.filter((s) => s.state === 'pair').length;
  if (pairs === e.slots.length) return 'available';
  return e.slots.some((s) => s.state !== 'none') ? 'partial' : 'unavailable';
}

export function ProfileView({ data, participantRef }: { data: AssessmentDataset; participantRef: string }) {
  const t = useSp();
  const names = useNames(data);
  const [params, setParams] = useSearchParams();
  const [view, setView] = useState<Record<string, 'chart' | 'table'>>({});
  const all = buildPassport(data, participantRef);
  const filter = ctxScope(all, params.get('prog') ?? 'all');
  const ev = buildPassport(data, participantRef, filter.scope);
  const cards = ev.enrolments;

  const setProg = (v: string) => {
    const next = new URLSearchParams(params);
    if (v === 'all') next.delete('prog');
    else next.set('prog', v);
    setParams(next, { replace: true });
  };

  const progSelect = (
    <Sel
      id="sp-pp"
      label={t('f_prog')}
      value={filter.value}
      onChange={setProg}
      options={[
        ['all', t('a_prog')],
        ...all.enrolments.map((e): [string, string] => [ctxValue(e), ctxText(names, e)]),
      ]}
    />
  );

  const table = (e: EnrolmentEvidence) => {
    const columns: Column<SkillSlot>[] = [
      { id: 'sk', head: t('th_sk'), label: t('th_sk'), cell: (s) => names.skill(s.skill) },
      {
        id: 'pre',
        head: t('pre_s'),
        label: t('pre_s'),
        cell: (s) => (s.pre === null ? <MissingCell /> : <span className={sp.num}>{s.pre}</span>),
      },
      {
        id: 'post',
        head: t('post_s'),
        label: t('post_s'),
        cell: (s) => (s.post === null ? <MissingCell /> : <span className={sp.num}>{s.post}</span>),
      },
      { id: 'chg', head: t('th_chg'), label: t('th_chg'), cell: (s) => <DifferenceChip diff={s.diff} /> },
      {
        id: 'na',
        head: t('th_na'),
        label: t('th_na'),
        cell: () => <span className={sp.num}>{sourceIds(e).length}</span>,
      },
      {
        id: 'src',
        head: t('th_src'),
        label: t('th_src'),
        cell: () =>
          sourceIds(e).length ? (
            <span>
              {sourceIds(e).map((id) => (
                <Ltr key={id} className={sp.id}>
                  {id}{' '}
                </Ltr>
              ))}
            </span>
          ) : (
            <MissingCell />
          ),
      },
      {
        id: 'dates',
        head: t('th_dates'),
        label: t('th_dates'),
        cell: () => <DateRange dates={sourceDates(e)} />,
      },
    ];
    return (
      <ResponsiveTable caption={ctxText(names, e)} columns={columns} rows={e.slots} rowKey={(s) => s.skill} />
    );
  };

  const points = timePoints(cards);
  const perSkill = new Map<string, number>();
  for (const p of points) perSkill.set(p.skill, (perSkill.get(p.skill) ?? 0) + 1);
  const enoughForLine = [...perSkill.values()].some((n) => n >= 2);

  const tlTable = () => {
    const rows = [...points].sort((a, b) =>
      a.skill === b.skill ? (a.date < b.date ? -1 : 1) : a.skill < b.skill ? -1 : 1,
    );
    const columns: Column<(typeof rows)[number]>[] = [
      { id: 'sk', head: t('th_sk'), label: t('th_sk'), cell: (p) => names.skill(p.skill) },
      { id: 'ctx', head: t('th_ctx'), label: t('th_ctx'), cell: (p) => ctxText(names, p.e) },
      {
        id: 'type',
        head: t('th_type'),
        label: t('th_type'),
        cell: (p) => t(p.kind === 'pre' ? 'pre' : 'post'),
      },
      { id: 'date', head: t('th_date'), label: t('th_date'), cell: (p) => <Ltr>{p.date}</Ltr> },
      {
        id: 'score',
        head: t('th_score'),
        label: t('th_score'),
        cell: (p) => <span className={sp.num}>{p.value}</span>,
      },
      { id: 'ref', head: t('th_ref'), label: t('th_ref'), cell: (p) => <Ltr className={sp.id}>{p.id}</Ltr> },
    ];
    return (
      <ResponsiveTable
        caption={t('tl_t')}
        columns={columns}
        rows={rows}
        rowKey={(p) => `${p.id}-${p.skill}-${p.kind}`}
      />
    );
  };

  return (
    <div className={sp.wrap}>
      <ParticipantBar data={data} participantRef={participantRef} view="profile" extra={progSelect} />
      <section className={`${tstyles.card} ${sp.head}`}>
        <div className={sp.head1}>
          <span className={`${sp.seal} ${sp.sm}`} aria-hidden="true">
            <TIcon name="passport" />
          </span>
          <div>
            <span className={sp.eb}>{t('ph_eb')}</span>
            <b className={`${sp.ref} ${sp.sm}`}>
              <Ltr>{participantRef}</Ltr>
            </b>
          </div>
          <div className={an.push}>
            <EvidenceBadge status={all.status} />
          </div>
        </div>
      </section>

      {cards.length === 0 ? (
        <StateBox kind="nd" title={t('no_enr_t')} body={t('no_enr_s')} />
      ) : (
        cards.map((e) => {
          const key = `${e.programId}-${e.cohort}`;
          const st = enrolmentStatus(e);
          const pairs = e.slots.filter((s) => s.state === 'pair').length;
          const mode = view[key] ?? 'chart';
          return (
            <section
              key={key}
              className={tstyles.card}
              style={{ padding: 18 }}
              aria-labelledby={`sp-h-${key}`}
            >
              <div className={an.ct}>
                <div>
                  <h2 id={`sp-h-${key}`}>
                    {names.programById(e.programId)} <span className={sp.co}>{names.cohort(e.cohort)}</span>
                  </h2>
                  <p>{t('pf_ctx', { a: pairs, b: e.slots.length })}</p>
                </div>
                {st === 'unavailable' ? null : (
                  <ViewToggle
                    value={mode}
                    onChange={(v) => setView((o) => ({ ...o, [key]: v }))}
                    label={t('chart_v') + ' / ' + t('table_v')}
                  />
                )}
                <EvidenceBadge status={st} />
              </div>
              {e.slots.some((s) => s.ambiguous) ? (
                <div className={`${sp.banner} ${sp.warn}`} role="note">
                  <TIcon name="warn" />
                  <span>{t('amb_b')}</span>
                </div>
              ) : null}
              {st === 'partial' ? (
                <div className={sp.banner} role="note">
                  <TIcon name="info" />
                  <span>{t('pf_part')}</span>
                </div>
              ) : null}
              {st === 'unavailable' ? (
                <StateBox kind="nd" title={t('st_i2_t')} body={t('st_i2_s')} />
              ) : mode === 'table' ? (
                table(e)
              ) : (
                <>
                  <div className={sp.lg} aria-hidden="true">
                    <span className={sp.pre}>
                      <i />
                      {t('pre')}
                    </span>
                    <span className={sp.post}>
                      <i />
                      {t('post')}
                    </span>
                    <span className={sp.na2}>
                      <i />
                      {t('nrec')}
                    </span>
                  </div>
                  <div className={sp.chart}>
                    <ChartAxis />
                    {e.slots.map((s) => (
                      <ComparisonRow key={s.skill} slot={s} enrolment={e} names={names} />
                    ))}
                  </div>
                </>
              )}
              <p className={an.src}>
                {t('nc')} {t('pf_n', { n: pairs })}
              </p>
            </section>
          );
        })
      )}

      {cards.length ? (
        <section className={tstyles.card} style={{ padding: 18 }} aria-labelledby="sp-h-tl">
          <div className={an.ct}>
            <div>
              <h2 id="sp-h-tl">{t('tl_t')}</h2>
              {enoughForLine ? <p>{t('tl_s')}</p> : null}
            </div>
          </div>
          {enoughForLine ? (
            <>
              <ViewToggle
                value={view.tl ?? 'chart'}
                onChange={(v) => setView((o) => ({ ...o, tl: v }))}
                label={t('chart_v') + ' / ' + t('table_v')}
              />
              <div style={{ marginBlockStart: 12 }}>
                {(view.tl ?? 'chart') === 'table' ? (
                  tlTable()
                ) : (
                  <>
                    <div className={sp.lg} aria-hidden="true">
                      <span className={sp.pre}>
                        <i />
                        {t('pre')}
                      </span>
                      <span className={sp.post}>
                        <i />
                        {t('post')}
                      </span>
                      <span className={sp.join}>
                        <i />
                        {t('tl_lg')}
                      </span>
                    </div>
                    <TimeLanes points={points} names={names} />
                  </>
                )}
              </div>
              {cards.length > 1 ? (
                <div className={sp.banner} role="note" style={{ marginBlockStart: 12 }}>
                  <TIcon name="info" />
                  <span>{t('tl_nc')}</span>
                </div>
              ) : null}
            </>
          ) : (
            <StateBox kind="nd" title={t('st_i3_t')} body={t('st_i3_s')} />
          )}
        </section>
      ) : null}
    </div>
  );
}
