# S2-BL-031 Quality Report

Backend slice: accessibility presentation metadata, bidi isolation contract, exact number parsing verification, and an honest future manual-evidence matrix.

- Every catalog status carries text plus a non-color indicator and an accessible label; status is never color-only, and accessible names never embed protected values or withheld reasons.
- Mixed AR/EN text is split into segments with identifiers, signed numbers, percentages and units isolated LTR, so logical order cannot flip.
- Number parsing (AC-268/AC-316): Arabic-Indic and Western digits store one exact value; ambiguous separators are refused without a declared separator and never silently reinterpreted; signed decimals parse exactly.
- The journey matrix records keyboard, focus, screen-reader, grayscale, bidi and unit checks as NOT RUN for every Must journey in both locales. No browser or assistive-technology pass and no compliance level is claimed.
- Due API routes API-L-01/API-S-09 were bound in BL-016; API-I-02/API-I-07/API-M-04 were bound in earlier cards and are not reimplemented here.
- Synthetic L2 data only. Python 3.14.10 Windows verification NOT RUN locally.

## Frontend requirements for Ahmed

- Every interactive element needs a visible focus indicator and logical focus order in RTL and LTR; no action may require a mouse.
- Status badges must render the catalog label plus its non-color indicator; never color alone, and never put withheld values or reasons in aria text.
- Charts need a text/table alternative; form errors need text plus a non-color marker linked via aria-describedby/aria-invalid.
- Wrap bidi-isolated segments in `<bdi dir="ltr">`; keep units explicit beside every value (pp versus %).
- Manual evidence still required before any accessibility claim: keyboard-only journey completion, one screen reader per locale, grayscale state check, 390px and 200% zoom checks. Record PASS/FAIL with evidence per journey and locale.
