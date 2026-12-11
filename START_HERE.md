# Start Procurement Intelligence

1. Start Docker Engine or Docker Desktop with Compose v2.
2. Keep the secret directory accessible only to the local operator and Docker. On Windows-mounted filesystems, restrict its permissions on the Windows host.
3. From the project root, run the following commands.

```bash
python3 scripts/create_local_secrets.py
docker compose up --build -d --wait
docker compose run --rm migrate python -m app.cli owner create my-username
```

Replace `my-username` with your username and enter a password at the hidden prompts. On WSL, use Docker's Linux CLI integration for the interactive prompt. If you use the Windows CLI, run the owner command from a Windows terminal.

Open [http://localhost:3000](http://localhost:3000) and sign in. Use **Language** on the sign-in page or in the account header to switch between English and Spanish. Open **Comparisons** to search saved comparisons.

1. Choose **New comparison** and describe the purchase. Use **Prepare requirements with AI** when a provider is configured, or enter requirements manually. Confirm the ranking priorities to save the comparison and open quotation intake.
2. In **Add quotations**, upload a supported document, paste text, or enter the details manually. The application retains the original source.
3. In **Review details**, check the facts against the evidence and correct them as needed. Confirm the displayed data. A confirmation records a data review.
4. In **Compare and report**, check the mandatory conditions, applied exchange rates, and preliminary recommendation. Save a report version to download Markdown or JSON. Edit or copy any unsent supplier questions from the report draft.

See [local operations](infra/README.md) for provider configuration, password reset, backup, and restore. Use the [reference fixture](fixtures/reference-case.json) to explore the evaluation with synthetic data.
