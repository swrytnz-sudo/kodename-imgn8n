# ChatGPT design intake

Rules for ChatGPT (or any assistant) adding design information to this repo (`swrytnz-sudo/kodename-imgn8n`).

- Write only inside `imgn8-android/docs/design/`. One Markdown file per topic, named `TOPIC_NAME.md` (see `CLOUD_IDENTITY.md`).
- Do not edit `launcher/` code, build files, or `os/` handoffs from a design task.
- Commit to a branch named `design/<topic>` and open a pull request to `main`; never push straight to `main`.
- Start each file with: `# Title`, a one-line purpose, then `Status: draft | approved`.
- Cover: goals, screens/flows, colours/typography/components, open questions. Keep it concise and concrete.
- Never include API keys or secrets.
- If a design affects the launcher, add a short "Implementation notes" section naming the files likely affected (e.g. `launcher/app/src/main/kotlin/com/imgn8/launcher/ui/`).
