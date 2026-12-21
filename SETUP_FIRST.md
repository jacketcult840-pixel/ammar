# Before First Deploy

1. **Rotate the old credentials** that were previously stored in `config.py`.
2. Push this project to GitHub. Real secrets are intentionally not included.
3. Add the replacement credentials to your hosting provider as environment variables, or use Streamlit **App → Settings → Secrets**.
4. Use `.env.example` or `.streamlit/secrets.toml.example` as the list of required secret names.
5. Start the app with `streamlit run app.py`.

Do not rename `scraper.py`; `pipeline.py` imports that exact filename.


## Product specification rule
Every product is forced to use `Inner: Polyester Lining`. Any source Inner value is replaced automatically.
