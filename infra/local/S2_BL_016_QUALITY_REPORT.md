# S2-BL-016 Quality Report

Backend slice: AR/EN message catalog, status/unit dictionary, locale and digit-display preferences.

- API-L-01 `GET /api/v1/i18n/catalog?locale=ar|en` bound through M15 ports and composition; authenticated, ETag/304, cacheable, no tenant data.
- API-S-09 `PATCH /api/v1/me/preferences` bound through HTTP/composition; CSRF required, closed locale/digits vocabulary, last-write-wins, display only.
- Stored exact values never change with locale or digit preference; 12.5 pp renders with the same stored value and explicit unit in AR and EN; Arabic-Indic digits are display only.
- Withheld wording reveals no protected value or detailed reason and never claims anonymity.
- Migration 026 stores preferences under forced tenant RLS with closed vocabulary.
- Synthetic L2 data only. Python 3.14.10 Windows verification NOT RUN locally.

## Frontend requirements for Ahmed

- Set `lang`/`dir` from the catalog `direction` (ar=rtl, en=ltr); use logical CSS properties so layouts mirror automatically.
- Wrap identifiers, signed numbers, percentages, units and dates in `<bdi dir="ltr">` with nowrap so bidi order never flips values.
- Render status/unit labels only from API-L-01 keys; never hardcode LTR strings or invent a withheld reason.
- Switching locale or digits must preserve inputs, state, scope and stored values; digits preference is display only.
- Human RTL/LTR journey check (AC-043) remains Ahmed's review gate; backend evidence does not claim it.
