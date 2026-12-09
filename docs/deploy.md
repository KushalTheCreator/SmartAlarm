# Deploying the web app

WakeAlert runs free on [Streamlit Community Cloud](https://share.streamlit.io).

1. Push this repo to GitHub (public).
2. Go to [share.streamlit.io](https://share.streamlit.io), sign in with GitHub,
   and choose **Create app**.
3. Pick this repo and set the main file to `app.py`.
4. Under **Advanced settings → Secrets**, paste your keys:

   ```toml
   TOMTOM_API_KEY = "your-key"
   ```

5. Deploy. The link is public and needs no login.

Only add `SUPABASE_URL` and `SUPABASE_SERVICE_KEY` to the secrets if you want
the public app to be able to send plans to your clock — anyone with the link
would then be able to. See [governance.md](governance.md) for why.

Never commit `.streamlit/secrets.toml`; `.gitignore` already excludes it.
