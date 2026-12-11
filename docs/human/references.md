# Primary references and decision provenance

Reviewed on **10 December 2026**. These references informed the design. Concrete timeouts, file limits, task order and product behavior are project choices, not universal requirements or certification claims. During implementation, check the official documentation for the actual dependency versions selected and locked.

| Area | Primary source | Use in this design |
|---|---|---|
| Passwords | [OWASP Password Storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) | Maintained password hashing and parameter selection |
| Login controls | [OWASP Authentication](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html) | Long passphrases, generic errors and bounded login attempts |
| Sessions | [OWASP Session Management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) | Cookie protection, token lifecycle and revocation |
| Request forgery | [OWASP CSRF Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) | Bound CSRF tokens and Origin verification |
| Uploads | [OWASP File Upload](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html) | Layered admission, quarantine and processing limits |
| Untrusted model inputs | [OWASP Prompt Injection Prevention](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html) | Limited model authority, validation and human review |
| Containers | [Docker Engine security](https://docs.docker.com/engine/security/) | Restrict privileges, mounts and daemon access |
| Antivirus | [ClamAV installation](https://docs.clamav.net/manual/Installing.html) | Supported scanner operation and resource prerequisites |
| OCR | [Tesseract documentation](https://tesseract-ocr.github.io/tessdoc/) | Printed-text recognition and language configuration |
| Queue claims | [PostgreSQL SELECT](https://www.postgresql.org/docs/current/sql-select.html) | Short locked claims using SKIP LOCKED |
| Backups | [PostgreSQL SQL dump](https://www.postgresql.org/docs/current/backup-dump.html) | Logical database snapshots; external artifacts need their own consistent backup |
| Frontend proxy | [Next.js route handlers](https://nextjs.org/docs/app/api-reference/file-conventions/route) | Server request/response boundary |
| Hosting limits | [Vercel function limits](https://vercel.com/docs/functions/limitations) and [large-request opt-in announcement](https://vercel.com/changelog/vercel-functions-now-support-request-bodies-up-to-20mib) | Validate the deployed path; this MVP does not depend on a larger beta upload allowance |
| Exchange rates | [ECB reference rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html) | Official EUR-based reference feed and publication metadata |
| Accessibility | [WCAG 2.2](https://www.w3.org/TR/WCAG22/) | Target accessibility behavior for the implemented interface |
| Structured boundaries | [JSON Schema 2020-12](https://json-schema.org/draft/2020-12) | Proposal, rule-set and FX structure validation |
| Development instructions | [AGENTS.md](https://agents.md/) | A discoverable repository-root instruction file, with project-specific plans and evidence |
| Change vocabulary | [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/) | Typed change subjects; emojis and extended body sections are owner preferences |

The fictional quotation values and the request for one account come from the owner's supplied case and instructions. No external source verifies those quotations as real commercial offers. The 1.10 rate is deliberately retained as a supplied fictional input, not presented as a current market rate.

The agent workflow uses plain instructions, structured task dependencies, recorded evidence and resumable handoffs. Those project-specific files do not claim to be a universal industry standard or guarantee an agent will execute perfectly without oversight.
