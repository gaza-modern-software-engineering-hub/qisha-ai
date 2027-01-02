import type { StepContext } from '../context';
import { Num, useRich, useT } from '../i18nRich';
import { ImportIcon, type ImportIconName } from '../icons';
import { BackButton, Footer, NextButton, Panel } from '../parts/Panel';
import { SkeletonRows, StateBox } from '../parts/StateBox';
import type { SeverityFilter } from '../types';
import { continueBlockedReason, filterFindings, validationCounts } from '../wizard';
import styles from '../DataImport.module.css';

type CardKind = 'ok' | 'wn' | 'er';

function SummaryCard({
  kind,
  icon,
  label,
  count,
  total,
  noData,
  pressed,
  onToggle,
}: {
  kind: CardKind;
  icon: ImportIconName;
  label: string;
  count: number;
  total: number;
  noData: boolean;
  /** undefined → not a filter (valid card). */
  pressed?: boolean;
  onToggle?: () => void;
}) {
  const t = useT();
  const rich = useRich();
  const zero = count === 0 || noData ? ` ${styles.zero}` : '';
  const inner = (
    <>
      <span className={styles.t}>
        <i>
          <ImportIcon name={icon} />
        </i>
        {label}
      </span>
      <span className={styles.big}>{noData ? '—' : <Num>{count}</Num>}</span>
      <small>{noData ? t('v_none') : rich('of_n', { n: <Num>{total}</Num> })}</small>
      <span className={styles.pc}>
        <i style={{ inlineSize: `${noData ? 0 : (count / total) * 100}%` }} />
      </span>
    </>
  );
  const cls = `${styles.sc} ${styles[kind]}${zero}`;
  return onToggle && count > 0 && !noData ? (
    <button type="button" className={cls} aria-pressed={pressed} onClick={onToggle}>
      {inner}
    </button>
  ) : (
    <div className={cls}>{inner}</div>
  );
}

export function ValidationStep({ ctx }: { ctx: StepContext }) {
  const t = useT();
  const rich = useRich();
  const { data, state, preview, dispatch } = ctx;
  const counts = validationCounts(data, preview);
  const noData = preview === 'empty';
  const reason = continueBlockedReason(state, preview);
  const replace = () => {
    ctx.resetPreview();
    dispatch({ type: 'REMOVE_FILE', data });
  };
  const toggle = (sev: 'error' | 'warning') =>
    dispatch({ type: 'SET_SEVERITY', severity: state.filter.severity === sev ? 'all' : sev });

  const summary = (
    <div className={styles.sm3}>
      <SummaryCard
        kind="ok"
        icon="ok"
        label={t('valid')}
        count={counts.valid}
        total={counts.total}
        noData={noData}
      />
      <SummaryCard
        kind="wn"
        icon="warn"
        label={t('warns')}
        count={counts.warnings}
        total={counts.total}
        noData={noData}
        pressed={state.filter.severity === 'warning'}
        onToggle={() => toggle('warning')}
      />
      <SummaryCard
        kind="er"
        icon="err"
        label={t('errs')}
        count={counts.errors}
        total={counts.total}
        noData={noData}
        pressed={state.filter.severity === 'error'}
        onToggle={() => toggle('error')}
      />
    </div>
  );

  let body;
  if (preview === 'loading')
    body = (
      <>
        <div style={{ blockSize: 14 }} />
        <SkeletonRows rows={6} height={34} />
      </>
    );
  else if (preview === 'failure')
    body = (
      <>
        <div style={{ blockSize: 14 }} />
        <StateBox kind="failure" prefix="f4" onRetry={ctx.resetPreview} onReplace={replace} />
      </>
    );
  else if (noData)
    // "Nothing to validate" is NOT "no issues": no check ran.
    body = (
      <>
        <div style={{ blockSize: 14 }} />
        <div className={`${styles.empty} ${styles.ndp}`} role="status">
          <span className={`${styles.eic} ${styles.nd}`}>
            <ImportIcon name="sheet" />
          </span>
          <span className={styles.tag}>{t('v_none')}</span>
          <b>{t('e4_t')}</b>
          <p>{t('e4_s')}</p>
          <div className={styles.row}>
            <button type="button" className={`${styles.bt} ${styles.gh} ${styles.sm}`} onClick={replace}>
              {t('replace')}
            </button>
          </div>
        </div>
      </>
    );
  else if (preview === 'clean')
    body = (
      <>
        <div style={{ blockSize: 14 }} />
        <div className={`${styles.empty} ${styles.okp}`} role="status">
          <span className={`${styles.eic} ${styles.ok}`}>
            <ImportIcon name="ok" />
          </span>
          <span className={styles.tag} style={{ background: 'var(--okb)', color: 'var(--ok)' }}>
            {t('v_clean')}
          </span>
          <b>{t('cl_t')}</b>
          <p>{t('cl_s')}</p>
        </div>
      </>
    );
  else {
    const columnsWithFindings = [...new Set(data.findings.map((f) => f.columnIndex))].sort((a, b) => a - b);
    const shown = filterFindings(data.findings, state.filter);
    const segs: { key: SeverityFilter; label: string; n: number }[] = [
      { key: 'all', label: t('f_all'), n: data.findings.length },
      { key: 'error', label: t('errs'), n: counts.errors },
      { key: 'warning', label: t('warns'), n: counts.warnings },
    ];
    body = (
      <>
        <div className={styles.vbar} role="group" aria-label={t('f_l')}>
          <div className={styles.seg} role="group">
            {segs.map((s) => (
              <button
                key={s.key}
                type="button"
                aria-pressed={state.filter.severity === s.key}
                onClick={() => dispatch({ type: 'SET_SEVERITY', severity: s.key })}
              >
                {s.label} <Num>{s.n}</Num>
              </button>
            ))}
          </div>
          <div className={styles.fg}>
            <label htmlFor="import-col-filter">{t('f_col')}</label>
            <div className={styles.sel}>
              <select
                id="import-col-filter"
                value={String(state.filter.column)}
                onChange={(e) =>
                  dispatch({
                    type: 'SET_COLUMN',
                    column: e.target.value === 'all' ? 'all' : Number(e.target.value),
                  })
                }
              >
                <option value="all">{t('f_allc')}</option>
                {columnsWithFindings.map((c) => (
                  <option key={c} value={c}>
                    {data.columns[c].name}
                  </option>
                ))}
              </select>
              <ImportIcon name="down" />
            </div>
            <span className={styles.cnt} aria-live="polite">
              {rich('fshow', { a: <Num>{shown.length}</Num>, b: <Num>{data.findings.length}</Num> })}
            </span>
          </div>
        </div>
        {shown.length === 0 ? (
          // No matching results for the current filters: different from "no findings" and from "no data".
          <div className={styles.empty} role="status">
            <span className={styles.eic}>
              <ImportIcon name="search" />
            </span>
            <b>{t('nr_t')}</b>
            <p>{t('nr_s')}</p>
            <div className={styles.row}>
              <button
                type="button"
                className={`${styles.bt} ${styles.pr} ${styles.sm}`}
                onClick={() => dispatch({ type: 'RESET_FILTERS' })}
              >
                {t('reset')}
              </button>
            </div>
          </div>
        ) : (
          <div className={styles.tw} tabIndex={0} role="region" aria-label={t('tbl2_l')}>
            <table className={`${styles.sheet} ${styles.vt}`}>
              <thead>
                <tr>
                  <th scope="col">{t('th_sev')}</th>
                  <th scope="col">{t('th_row')}</th>
                  <th scope="col">{t('th_col')}</th>
                  <th scope="col">{t('th_find')}</th>
                  <th scope="col">{t('th_val')}</th>
                  <th scope="col">{t('th_fix')}</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((f) => {
                  const err = f.severity === 'error';
                  const col = data.columns[f.columnIndex];
                  return (
                    <tr key={`${f.row}-${f.columnIndex}`} className={err ? styles.er : styles.wn}>
                      <td>
                        <span className={`${styles.sev} ${err ? styles.er : styles.wn}`}>
                          <ImportIcon name={err ? 'err' : 'warn'} />
                          {t(err ? 'sev_er' : 'sev_wn')}
                        </span>
                      </td>
                      <td>
                        <Num>{f.row}</Num>
                      </td>
                      <td dir="ltr" style={{ textAlign: 'start' }}>
                        <span
                          className={styles.lt}
                          style={{ display: 'inline-grid', verticalAlign: 'middle', marginInlineEnd: 6 }}
                        >
                          {col.letter}
                        </span>
                        {col.name}
                      </td>
                      <td className={styles.wrap}>{t(`msg_${f.messageId}`)}</td>
                      <td>
                        <span className={styles.fix}>
                          <s>{f.found ?? t('emptyv')}</s>
                        </span>
                      </td>
                      <td>
                        <span className={styles.fix}>
                          <ImportIcon name="arrow" />
                          <u>{f.suggested ?? t('fx_src')}</u>
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </>
    );
  }

  return (
    <Panel
      titleKey="v"
      footer={
        <Footer
          left={<BackButton onClick={() => dispatch({ type: 'BACK' })} />}
          extra={
            <button type="button" className={`${styles.bt} ${styles.gh}`} onClick={replace}>
              <ImportIcon name="import" />
              {t('replace')}
            </button>
          }
          right={
            <NextButton
              reasonKey={reason}
              onActivate={() => dispatch({ type: 'NEXT' })}
              onBlocked={(r) => {
                ctx.notify(r);
                ctx.announce(r);
              }}
            />
          }
        />
      }
    >
      {summary}
      {body}
      <div style={{ blockSize: 10 }} />
      <div className={styles.note}>
        <ImportIcon name="info" />
        <div>{t('v_note')}</div>
      </div>
    </Panel>
  );
}
