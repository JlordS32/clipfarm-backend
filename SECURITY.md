# Security

Please do not open a public issue for a security problem. Use **Report a vulnerability** on this repository's Security tab, and include the steps to reproduce it.

ClipFarm is built to run on one person's computer. The API listens on `127.0.0.1` only and needs a bearer token, and saved provider keys are encrypted in the database. Putting it on the internet is not supported.

Only the latest version on `main` gets fixes.
