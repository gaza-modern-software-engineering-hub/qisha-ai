import type { StepContext } from '../context';
import { Num, useRich, useT } from '../i18nRich';
import { ImportIcon } from '../icons';
import { BackButton, Footer, Panel } from '../parts/Panel';
import { mappedCount, validationCounts } from '../wizard';
import styles from '../DataImport.module.css';

export function ReviewStep({ ctx }: { ctx: StepContext }) {
  const t = useT();
  const rich = useRich();
  const { data, state, preview, dispatch } = ctx;
  const mapped = mappedCount(state.mapping);
  const total = data.columns.length;
  const counts = validationCounts(data, preview);
  const blocked = !state.agree;

  const start = () => {
    if (blocked) {
      ctx.notify(t('w_agree'));
      ctx.announce(t('w_agree'));
      return;
    }
    dispatch({ type: 'START_RUN' });
    ctx.announce(t('run_t'));
  };

  const footerLeft = state.cancelAsk ? (
    <span
      role="alertdialog"
      aria-label={t('cn_q')}
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        gap: 8,
        alignItems: 'center',
        fontSize: 13,
        fontWeight: 600,
      }}
    >
      {t('cn_q')}{' '}
      <button
        type="button"
        className={`${styles.bt} ${styles.gh} ${styles.sm}`}
        style={{ color: 'var(--er)' }}
        onClick={() => {
          dispatch({ type: 'RESET', data });
          ctx.resetPreview();
          ctx.notify(t('cn_done'));
          ctx.announce(t('cn_done'));
        }}
      >
        {t('cn_y')}
      </button>
      <button
        type="button"
        className={`${styles.bt} ${styles.pr} ${styles.sm}`}
        data-keep-editing
        onClick={() => {
          dispatch({ type: 'KEEP_EDITING' });
          ctx.requestFocus('[data-cancel]');
        }}
      >
        {t('cn_n')}
      </button>
    </span>
  ) : (
    <>
      <BackButton onClick={() => dispatch({ type: 'BACK' })} />
      <button
        type="button"
        className={`${styles.bt} ${styles.tx}`}
        data-cancel
        onClick={() => {
          dispatch({ type: 'ASK_CANCEL' });
          ctx.requestFocus('[data-keep-editing]');
        }}
      >
        {t('cancel')}
      </button>
    </>
  );

  return (
    <Panel titleKey="r" footer={<Footer left={footerLeft} right={null} />}>
      <div className={styles.g5}>
        <div className={styles.rv}>
          <h3>
            <ImportIcon name="sheet" />
            {t('rf')}
          </h3>
          <dl className={styles.kv2}>
            <dt>{t('k_name')}</dt>
            <dd dir="ltr" style={{ textAlign: 'start', overflowWrap: 'anywhere' }}>
              {data.file.name}
            </dd>
            <dt>{t('k_type')}</dt>
            <dd>{data.file.type}</dd>
            <dt>{t('k_size')}</dt>
            <dd>
              <Num>{data.file.displayedSize}</Num>
            </dd>
            <dt>{t('k_rows')}</dt>
            <dd>
              <Num>{data.file.rows}</Num>
            </dd>
            <dt>{t('k_cols')}</dt>
            <dd>
              <Num>{data.file.columns}</Num>
            </dd>
            <dt>{t('k_src')}</dt>
            <dd>
              <span className={`${styles.chip} ${styles.gd}`}>{t('k_fx')}</span>
            </dd>
          </dl>
        </div>
        <div className={styles.rv}>
          <h3>
            <ImportIcon name="governance" />
            {t('rv')}
          </h3>
          <ul className={`${styles.mm} ${styles.vv}`}>
            <li>
              <span className={styles.sev} style={{ background: 'var(--okb)', color: 'var(--ok)' }}>
                <ImportIcon name="ok" />
                {t('valid')}
              </span>
              <b>
                <Num>{counts.valid}</Num>
              </b>
            </li>
            <li>
              <span className={`${styles.sev} ${styles.wn}`}>
                <ImportIcon name="warn" />
                {t('warns')}
              </span>
              <b>
                <Num>{counts.warnings}</Num>
              </b>
            </li>
            <li>
              <span className={`${styles.sev} ${styles.er}`}>
                <ImportIcon name="err" />
                {t('errs')}
              </span>
              <b>
                <Num>{counts.errors}</Num>
              </b>
            </li>
          </ul>
          <div className={`${styles.note} ${styles.bl}`} style={{ marginBlockStart: 8, padding: '8px 12px' }}>
            <ImportIcon name="info" />
            <div>{t('rv_note')}</div>
          </div>
        </div>
        <div className={`${styles.rv} ${styles.mp}`}>
          <h3>
            <ImportIcon name="programs" />
            {t('rm')}{' '}
            <span className={styles.chip} style={{ marginInlineStart: 'auto' }}>
              {rich('rm_n', { a: <Num>{mapped}</Num>, b: <Num>{total}</Num> })}
            </span>
          </h3>
          <ul className={styles.mm}>
            {data.columns.map((c, j) => (
              <li key={c.letter}>
                <span className={styles.a}>{c.name}</span>
                <span className={styles.ar2} aria-hidden="true">
                  <ImportIcon name="arrow" />
                </span>
                <span className={`${styles.b}${state.mapping[j] ? '' : ` ${styles.x}`}`}>
                  {state.mapping[j] ? t(`d_${state.mapping[j]}`) : t('rm_un')}
                </span>
              </li>
            ))}
          </ul>
        </div>
      </div>
      <div className={styles.cf}>
        <div>
          <h3>{t('cf_t')}</h3>
          <p>{t('cf_p')}</p>
          <label>
            <input
              type="checkbox"
              checked={state.agree}
              onChange={(e) => dispatch({ type: 'SET_AGREE', agree: e.target.checked })}
            />
            <span>{t('cf_chk')}</span>
          </label>
        </div>
        <div className={styles.cta}>
          <button
            type="button"
            className={`${styles.bt} ${styles.gd}`}
            aria-disabled={blocked || undefined}
            aria-describedby={blocked ? 'import-why' : undefined}
            onClick={start}
          >
            <ImportIcon name="arrow" className={styles.fw} />
            {t('cf_go')}
          </button>
        </div>
      </div>
      {blocked && (
        <p className={styles.why} id="import-why" style={{ marginBlockStart: 8 }}>
          <ImportIcon name="info" />
          {t('w_agree')}
        </p>
      )}
    </Panel>
  );
}
