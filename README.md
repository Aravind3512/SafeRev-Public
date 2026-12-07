# SafeRev public read-only runtime

Run `python -m pip install -r requirements.txt`, then `streamlit run app.py`.
When a reviewed `public.json` sits beside `app.py`, the app reads that exact file.
The initial presentation snapshot is empty and NOT_QUALIFIED. Replace it only
after validating the bounded Nova result and reviewing its public fields.
Supabase is optional and is not configured for this presentation release.
The public app refuses operator/service-role keys and has no worker controls.
Source package/entrypoint only; no private datasets, queue, raw attempts or
credentials. The retained research_model.py supplies a strict JSON helper;
public UI never instantiates its model client. Operator store/worker are excluded.
