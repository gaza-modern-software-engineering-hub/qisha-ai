import { useId } from 'react';
import type { StepContext } from '../context';
import { Num, useT } from '../i18nRich';
import { ImportIcon } from '../icons';
import { Footer } from '../parts/Panel';
import { mappedCount, processingResult } from '../wizard';
import styles from '../DataImport.module.css';

const PHASES = ['ph1', 'ph2', 'ph3'] as const;

export function SummaryStep({ ctx }: { ctx: StepContext }) {
  const t = useT();
  const gradId = useId();
  const { data, state, dispatch } = ctx;
  const total = data.columns.length;

  if (state.run.status === 'running') {
    const pct = state.run.percent;
    const phase = PHASES[pct < 35 ? 0 : pct < 75 ? 1 : 2];
    return (
      <section className={`${styles.card} ${styles.pn} ${styles.enter}`} aria-labelledby="import-pt">
        <div className={styles.run}>
          <span className={styles.orb}>
            <ImportIcon name="spin" />
          </span>
          <h2 id="import-pt" className={styles.pt} tabIndex={-1} data-panel-title style={{ fontSize: 17 }}>
            {t('run_t')}
          </h2>
          <div
            className={`${styles.pg2} ${styles.busy}`}
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={pct}
            aria-label={t('run_t')}
          >
            <i style={{ inlineSize: `${pct}%` }} />
          </div>
          <div className={styles.ph}>
            {t(phase)} · <Num>{pct}%</Num>
          </div>
        </div>
      </section>
    );
  }

  // Simulated processing outcome: NOT a validation result. Failed rows 73–75 are a simulated interruption.
  const r = processingResult(data, state.retry);
  const fixed = state.retry === 'done';
  const C = 2 * Math.PI * 40;
  const mapped = mappedCount(state.mapping);
  return (
    <section className={`${styles.card} ${styles.pn} ${styles.enter}`} aria-labelledby="import-pt">
      <div className={styles.pnB} style={{ paddingBlockStart: 18 }}>
        <div className={styles.sx}>
          <div className={styles.sxTop}>
            <span className={styles.orb}>
              <ImportIcon name="check" />
            </span>
            <div>
              <span className={styles.badge2}>
                <ImportIcon name="info" />
                {t('x_b')}
              </span>
              <h2 id="import-pt" className={styles.pt} tabIndex={-1} data-panel-title>
                {t('x_t')}
              </h2>
              <p className={styles.s}>{t('x_s')}</p>
            </div>
            <div className={styles.rgw}>
              <div className={styles.rgb} role="img" aria-label={t('x_pct', { p: `${r.percent}%` })}>
                <svg viewBox="0 0 96 96" aria-hidden="true">
                  <defs>
                    <linearGradient id={gradId} x1="0" y1="0" x2="1" y2="1">
                      <stop offset="0" stopColor="#F5C36A" />
                      <stop offset="1" stopColor="#F5C36A" />
                    </linearGradient>
                  </defs>
                  <circle className={styles.tr} cx="48" cy="48" r="40" fill="none" strokeWidth="9" />
                  <circle
                    className={styles.fl}
                    cx="48"
                    cy="48"
                    r="40"
                    fill="none"
                    strokeWidth="9"
                    strokeLinecap="round"
                    strokeDasharray={C.toFixed(1)}
                    strokeDashoffset={(C * (1 - r.completed / r.rowsRead)).toFixed(1)}
                    style={{ ['--c' as string]: C.toFixed(1), stroke: `url(#${gradId})` }}
                  />
                </svg>
                <b>
                  <Num>{r.percent}%</Num>
                </b>
              </div>
              <div className={styles.rgt}>
                <b>{t('x_ring')}</b>
                {t('x_pct', { p: `${r.percent}%` })}
              </div>
            </div>
          </div>
          <div className={styles.stt}>
            <div>
              <small>{t('x_read')}</small>
              <b>
                <Num>{r.rowsRead}</Num>
              </b>
            </div>
            <div>
              <small>{t('x_done')}</small>
              <b>
                <Num>{r.completed}</Num>
              </b>
            </div>
            <div className={styles.gd}>
              <small>{t('x_fail')}</small>
              <b>
                <Num>{r.failed}</Num>
              </b>
            </div>
            <div>
              <small>{t('x_map')}</small>
              <b>
                <Num>
                  {mapped}/{total}
                </Num>
              </b>
            </div>
          </div>
          <div
            className={styles.sbar}
            role="img"
            aria-label={`${t('lg_done')} ${r.completed}, ${t('lg_fail')} ${r.failed}`}
          >
            <i className={styles.a} style={{ flexGrow: r.completed }} />
            <i className={styles.f} style={{ flexGrow: r.failed }} />
          </div>
          <div className={styles.lgd}>
            <span>
              <i className={styles.a} />
              {t('lg_done')} <Num>{r.completed}</Num>
            </span>
            <span>
              <i className={styles.f} />
              {t('lg_fail')} <Num>{r.failed}</Num>
            </span>
          </div>
        </div>
        <div className={styles.g6}>
          <div className={styles.card} style={{ boxShadow: 'none', padding: 16 }}>
            <div className={styles.ch} style={{ marginBlockEnd: 8 }}>
              <div>
                <h3 style={{ fontSize: 14.5, fontWeight: 700 }}>{t('xf_t')}</h3>
                <p className={styles.sub}>{t('xf_s')}</p>
              </div>
            </div>
            <div className={`${styles.tw} ${styles.ftbl}`} tabIndex={0} role="region" aria-label={t('xf_l')}>
              <table className={styles.sheet}>
                <thead>
                  <tr>
                    <th scope="col">{t('th_row')}</th>
                    <th scope="col">{t('xf_reason')}</th>
                    <th scope="col" />
                  </tr>
                </thead>
                <tbody>
                  {data.processing.failedRows.map((row) => (
                    <tr key={row}>
                      <td>
                        <Num>{row}</Num>
                      </td>
                      <td>{t('xf_reason')}</td>
                      <td>
                        <span
                          className={`${styles.sev}${fixed ? '' : ` ${styles.wn}`}`}
                          style={fixed ? { background: 'var(--okb)', color: 'var(--ok)' } : undefined}
                        >
                          <ImportIcon name={fixed ? 'ok' : 'warn'} />
                          {t(fixed ? 'xf_yes' : 'xf_no')}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className={styles.note} style={{ marginBlockStart: 10 }}>
              <ImportIcon name="info" />
              <div>{t('xf_pend')}</div>
            </div>
            <div style={{ marginBlockStart: 12 }}>
              {fixed ? (
                <div className={`${styles.note} ${styles.bl}`} role="status">
                  <ImportIcon name="ok" />
                  <div>{t('xf_ok')}</div>
                </div>
              ) : (
                <button
                  type="button"
                  className={`${styles.bt} ${styles.pr} ${styles.sm}`}
                  aria-disabled={state.retry === 'running' || undefined}
                  onClick={() => {
                    if (state.retry === 'running') return;
                    dispatch({ type: 'RETRY_START' });
                    ctx.announce(t('xf_run'));
                  }}
                >
                  <ImportIcon name="retry" />
                  {state.retry === 'running' ? t('xf_run') : t('xf_btn')}
                </button>
              )}
            </div>
          </div>
          <div className={styles.card} style={{ boxShadow: 'none', padding: 16 }}>
            <h3 style={{ fontSize: 14.5, fontWeight: 700, marginBlockEnd: 10 }}>{t('sva_t')}</h3>
            <div className={styles.g6} style={{ marginBlockStart: 0 }}>
              <div>
                <b style={{ fontSize: 12, color: 'var(--p)' }}>{t('sim_h')}</b>
                <ul className={`${styles.sa} ${styles.y}`} style={{ marginBlockStart: 8 }}>
                  {['sim1', 'sim2', 'sim3', 'sim4'].map((k) => (
                    <li key={k}>
                      <ImportIcon name="check" />
                      {t(k)}
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <b style={{ fontSize: 12, color: 'var(--m)' }}>{t('act_h')}</b>
                <ul className={`${styles.sa} ${styles.n}`} style={{ marginBlockStart: 8 }}>
                  {['act1', 'act2', 'act3', 'act4'].map((k) => (
                    <li key={k}>
                      <ImportIcon name="x" />
                      {t(k)}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </div>
        </div>
      </div>
      <Footer
        left={<span />}
        right={
          <button
            type="button"
            className={`${styles.bt} ${styles.pr}`}
            onClick={() => {
              dispatch({ type: 'RESET', data });
              ctx.resetPreview();
            }}
          >
            <ImportIcon name="import" />
            {t('x_new')}
          </button>
        }
      />
    </section>
  );
}
