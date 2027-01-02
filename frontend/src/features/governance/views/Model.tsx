import { useGov } from '../context';
import { ADAPT, LANES, MCHG, MFLD, MREG, MRDY, OVR } from '../fixtures/data';
import { MODEL_LANES } from '../fixtures/vocab';
import { cellStatus } from '../model';
import { Banner, Bd, GIcon, Open, Section, Seg, StatusChip, Steps, g } from '../ui';

export function ModelView() {
  const { t, tx, lang, state, dispatch, say, notify } = useGov();
  const lane = MODEL_LANES.some((l) => l[0] === state.mlane) ? state.mlane : 'all';
  const models = MREG.filter((m) => lane === 'all' || m.lane === lane);
  const laneName = (id: string) => {
    const l = MODEL_LANES.find((x) => x[0] === id);
    return l ? (l[1] ? t(l[1]) : l[2]) : id;
  };
  return (
    <div className={g.wrap}>
      <Banner tone="warn" icon="spark" title={t('md_nc_t')}>
        {t('md_nc_s')}
      </Banner>

      <Section id="lanes" title={t('ln2_t')} sub={t('ln2_s')}>
        <div className={g.areas}>
          {LANES.map((l) => (
            <article key={l.id} className={g.area} aria-labelledby={`gv-l-${l.id}`}>
              <div className={g.ah}>
                <span className={g.ci}>
                  <GIcon name={l.ic} />
                </span>
                <StatusChip k={l.st} />
              </div>
              <h3 id={`gv-l-${l.id}`}>{tx(l.nm)}</h3>
              <p>{tx(l.ds)}</p>
              <p className={`${g.ov}`}>
                <GIcon name="user" />
                <span>{tx(l.ov)}</span>
              </p>
            </article>
          ))}
        </div>
      </Section>

      <Section id="reg" title={t('rg_t')} sub={t('rg_s')}>
        <Seg
          label={t('rg_f')}
          value={lane}
          onChange={(v) => {
            dispatch({ type: 'lane', id: v });
            say(t('nav_to', { x: laneName(v) }));
          }}
          options={MODEL_LANES.map((l) => [l[0], l[1] ? t(l[1]) : l[2]] as [string, string])}
        />
        <div className={g.tw} tabIndex={0} role="region" aria-label={`${t('rg_t')} · ${t('kb_scroll')}`}>
          <table className={g.tbl}>
            <caption>{t('rg_t')}</caption>
            <thead>
              <tr>
                <th scope="col">{t('rg_m')}</th>
                {MFLD.map((f) => (
                  <th key={f[0]} scope="col">
                    {lang === 'ar' ? f[2] : f[1]}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {models.map((m) => (
                <tr key={m.id}>
                  <th scope="row">
                    <Open type="mdl" id={m.id}>
                      <Bd>{m.id}</Bd> {tx(m.nm)}
                    </Open>
                  </th>
                  {MFLD.map((f) => (
                    <td key={f[0]}>
                      <StatusChip k={cellStatus(m.id, f[0], f[3])} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className={`${g.p} ${g.mut}`}>{t('md_dn')}</p>
      </Section>

      <Section id="rd" needsData title={t('rd_t')} sub={t('rd_s')}>
        <ul className={g.ul}>
          {MRDY.map((r) => (
            <li key={r.id}>
              <div>
                {tx(r.ti)}
                <small>{tx(r.de)}</small>
              </div>
              <StatusChip k={r.st} />
            </li>
          ))}
        </ul>
      </Section>

      <div className={g.g2}>
        <Section id="ov" title={t('ov_t')} sub={t('ov_s')}>
          <ul className={g.bl}>
            {OVR.map((o, i) => (
              <li key={i}>{tx(o)}</li>
            ))}
          </ul>
        </Section>
        <Section id="ad" title={t('ad_t')} sub={t('ad_s')}>
          <StatusChip k="proposed" />
          <ul className={g.bl}>
            {ADAPT.map((o, i) => (
              <li key={i}>{tx(o)}</li>
            ))}
          </ul>
        </Section>
      </div>

      <Section id="chg" title={t('ch_t')} sub={t('ch_s')}>
        <Steps items={MCHG.map((m, i) => [m[0], m[1], i < 4 ? 'proposed' : 'unavailable'] as const)} />
        <div className={g.row}>
          <Open type="rv" id="RV-07">
            {t('ch_op')}
          </Open>
          <button type="button" className={g.lk} onClick={() => notify(t('lk_t', { x: t('ch_ai') }))}>
            {t('ch_ai')}
          </button>
        </div>
      </Section>
    </div>
  );
}
