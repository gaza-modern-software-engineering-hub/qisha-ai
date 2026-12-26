import { useRef } from 'react';
import type { DragEvent, KeyboardEvent } from 'react';
import type { StepContext } from '../context';
import { Num, useT } from '../i18nRich';
import { ImportIcon } from '../icons';
import { Footer, NextButton, Panel } from '../parts/Panel';
import { continueBlockedReason } from '../wizard';
import styles from '../DataImport.module.css';

function UploadBar({ ctx }: { ctx: StepContext }) {
  const t = useT();
  const loading = ctx.preview === 'loading';
  const done = ctx.state.upload.status === 'ready' && !loading;
  const progress = loading ? 62 : ctx.state.upload.progress;
  return (
    <>
      <div
        className={`${styles.pg2}${done ? '' : ` ${styles.busy}`}`}
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={progress}
        aria-label={t('up_prog')}
      >
        <i style={{ inlineSize: `${progress}%` }} />
        {[25, 50, 75].map((p) => (
          <span key={p} className={styles.tk} style={{ insetInlineStart: `${p}%` }} />
        ))}
      </div>
      <div className={styles.pgl}>
        <span>{loading ? t('up_wait') : done ? <b>{t('up_done')}</b> : t('up_prog')}</span>
        <Num>{progress}%</Num>
      </div>
    </>
  );
}

function FileCard({ ctx }: { ctx: StepContext }) {
  const t = useT();
  const { file } = ctx.data;
  const loading = ctx.preview === 'loading';
  const done = ctx.state.upload.status === 'ready' && !loading;
  return (
    <div className={styles.fc}>
      <div className={styles.row}>
        <div className={styles.fi} aria-hidden="true">
          <ImportIcon name="sheet" />
          <em>CSV</em>
        </div>
        <div className={styles.grow}>
          <div className={styles.mt} style={{ margin: '0 0 2px' }}>
            {t('fc_l')}
          </div>
          <div className={styles.nm}>{file.name}</div>
          <div className={styles.mts}>
            <span className={styles.chip}>
              <Num>{file.displayedSize}</Num>
            </span>
            <span className={styles.chip}>
              <Num>{file.rows}</Num> {t('rows')}
            </span>
            <span className={styles.chip}>
              <Num>{file.columns}</Num> {t('cols')}
            </span>
            <span className={`${styles.chip} ${styles.gd}`}>{t('k_fx')}</span>
          </div>
        </div>
        <div className={styles.acts}>
          <span className={`${styles.stch} ${done ? styles.rdy : styles.busy}`}>
            <ImportIcon name={done ? 'check' : 'spin'} />
            {done ? t('st_ready') : t('st_up')}
          </span>
          <button
            type="button"
            className={`${styles.bt} ${styles.gh} ${styles.sm} ${styles.rm}`}
            data-remove-file
            aria-label={`${t('remove')}: ${file.name}`}
            onClick={() => {
              ctx.dispatch({ type: 'REMOVE_FILE', data: ctx.data });
              ctx.requestFocus('[data-dropzone]');
              ctx.announce(t('remove'));
            }}
          >
            <ImportIcon name="trash" />
            <span>{t('remove')}</span>
          </button>
        </div>
      </div>
      <UploadBar ctx={ctx} />
    </div>
  );
}

function DropZone({ ctx }: { ctx: StepContext }) {
  const t = useT();
  const ref = useRef<HTMLDivElement>(null);
  /** Both choosing and dropping load the SAMPLE fixture. A dropped file is deliberately never read. */
  const choose = () => {
    ctx.resetPreview();
    ctx.dispatch({ type: 'SELECT_FILE', data: ctx.data });
    ctx.requestFocus('[data-remove-file]');
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      choose();
    }
  };
  const over = (e: DragEvent, on: boolean) => {
    e.preventDefault();
    ref.current?.classList.toggle(styles.over, on);
  };
  return (
    <div
      ref={ref}
      className={styles.dz}
      role="button"
      tabIndex={0}
      data-dropzone
      aria-label={`${t('dz_t')}. ${t('dz_s')}`}
      onClick={choose}
      onKeyDown={onKey}
      onDragEnter={(e) => over(e, true)}
      onDragOver={(e) => over(e, true)}
      onDragLeave={(e) => over(e, false)}
      onDrop={(e) => {
        over(e, false);
        choose();
        ctx.notify(t('dz_s'));
      }}
    >
      <span className={styles.in} />
      <span className={styles.icw} aria-hidden="true">
        <span className={`${styles.tl} ${styles.t1}`} />
        <span className={`${styles.tl} ${styles.t2}`} />
        <span className={styles.ico}>
          <ImportIcon name="import" />
        </span>
      </span>
      <b className={styles.tIdle}>{t('dz_t')}</b>
      <b className={styles.tOver}>{t('dz_over')}</b>
      <p>{t('dz_s')}</p>
      <span className={styles.fmt}>
        <ImportIcon name="sheet" />
        {t('dz_fmt')}
      </span>
      <span className={`${styles.bt} ${styles.pr}`} aria-hidden="true">
        <ImportIcon name="sheet" />
        {t('dz_btn')}
      </span>
      <span className={styles.kbd} aria-hidden="true">
        {t('dz_key')}
      </span>
    </div>
  );
}

export function UploadStep({ ctx }: { ctx: StepContext }) {
  const t = useT();
  const { preview, state } = ctx;
  const hasFile = state.upload.status !== 'none' || preview === 'loading';
  const reason = continueBlockedReason(state, preview);
  return (
    <Panel
      titleKey="u"
      footer={
        <Footer
          left={<span />}
          right={
            <NextButton
              reasonKey={reason}
              onActivate={() => ctx.dispatch({ type: 'NEXT' })}
              onBlocked={(r) => {
                ctx.notify(r);
                ctx.announce(r);
              }}
            />
          }
        />
      }
    >
      <div className={styles.gu}>
        <div>
          {preview === 'failure' ? (
            <>
              <div className={`${styles.note} ${styles.er}`} role="alert">
                <ImportIcon name="err" />
                <div>
                  <b>{t('f1_t')}</b>
                  <br />
                  {t('f1_s')}
                </div>
                <button
                  type="button"
                  className={`${styles.bt} ${styles.pr} ${styles.sm}`}
                  onClick={() => {
                    ctx.resetPreview();
                    ctx.dispatch({ type: 'SELECT_FILE', data: ctx.data });
                    ctx.requestFocus('[data-remove-file]');
                  }}
                >
                  <ImportIcon name="retry" />
                  {t('retry')}
                </button>
              </div>
              <div style={{ blockSize: 12 }} />
              <DropZone ctx={ctx} />
            </>
          ) : hasFile ? (
            <FileCard ctx={ctx} />
          ) : (
            <DropZone ctx={ctx} />
          )}
        </div>
        <aside className={styles.side1}>
          <div className={styles.miniC}>
            <h3>{t('fmt_t')}</h3>
            <div className={styles.chips}>
              <span className={styles.chip}>
                <ImportIcon name="sheet" />
                CSV · {t('proposed')}
              </span>
              <span className={styles.chip}>
                <ImportIcon name="sheet" />
                XLSX · {t('proposed')}
              </span>
              <span className={`${styles.chip} ${styles.gd}`}>{t('pend')}</span>
            </div>
            <p>{t('fmt_s')}</p>
          </div>
          <div className={styles.miniC}>
            <h3>
              {t('tpl_t')}{' '}
              <span className={`${styles.chip} ${styles.gd}`} style={{ marginInlineStart: 6 }}>
                {t('tpl_ph')}
              </span>
            </h3>
            <button
              type="button"
              className={`${styles.bt} ${styles.gh} ${styles.sm}`}
              aria-disabled="true"
              aria-describedby="import-tpl-note"
              onClick={() => ctx.notify(t('tpl_toast'))}
            >
              <ImportIcon name="dl" />
              {t('tpl_btn')}
            </button>
            <p id="import-tpl-note">{t('tpl_s')}</p>
          </div>
        </aside>
      </div>
    </Panel>
  );
}
