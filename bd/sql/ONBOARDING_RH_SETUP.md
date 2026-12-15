# Install and validate Onboarding RH

**Run [ONBOARDING_RH.sql](ONBOARDING_RH.sql) manually in the intended SQL Server test database first.** This is the only Onboarding RH SQL file. It requires SQL Server 2016+ and JSON compatibility level 130 or higher. It is rerunnable and does not grant roles, enable countries, create employee records or upload documents. If the previous draft seed was already applied, the script classifies its known US/PR I-9 rule and existing snapshots as restricted.

## Set up access and draft rules

1. Run the file with `@ActorEmployeeId = NULL` to install the schema and module definitions. Verify the local PR, DO, US and MX catalog IDs; never copy IDs from another database.
2. Assign the flags below in Roles/Permissions. Add the applicable local `(role_id, country_id)` pairs to `dbo.onboarding_role_countries`. Each action and its country must match the **same role**. No country pairs means no access.
3. To import the 67 inactive draft requirements and trades for the 20 combinations, rerun the same file with `@ActorEmployeeId` set in your execution copy to the scoped catalog operator. It checks their grants, skips existing matches, and does not enable anything. Separate grouped task triggers and have HR, Legal and Safety validate the rules before activation.

| Module | Grants |
|---|---|
| `onboarding` | `can_view` for own context and files; `can_edit` for own upload/submission. `admin_actions` on the same role extends the applicable view/edit action to employees in scope. Context changes and conditional decisions require `can_edit` + `admin_actions`. |
| `onboarding-catalog` | `can_view` to list scoped countries; `can_edit` to manage settings, trades and rules. Separate from review. |
| `onboarding-review` | `can_edit` for HR's scoped queue and to review a submitted current version. No reviewer can approve their own evidence or a file they uploaded. |
| `onboarding-i9` | `can_edit` also required for staff to access restricted I-9 evidence and, together with the review grant, record formal verification. The employee chooses the evidence lists. Authorized HR can record the employee’s stated choice if they have no login. |
| `onboarding-safety` | `can_edit` for scoped site clearance. Clearance is separate from document approval and is not work authorization. |
| `onboarding-retention` | `can_edit` for manual scoped retention operations. Do not grant by default. |

## Enable the file boundary in a test environment

File uploads, links, downloads and retention are disabled by default. Before opting in, have the deployment owner configure and verify:

- A **private** persistent `onboarding` directory under the API's configured `UPLOAD_DIR`. Do not expose it through the web server. Restrict filesystem ACLs and apply equivalent controls to backups.
- Runtime `ONBOARDING_ENCRYPTION_KEY`: Fernet key from the deployment's secrets manager. The API encrypts bytes before they reach disk. Control key access and plan rotation/recovery; replacing a key without re-encrypting existing files makes them unreadable.
- Runtime `ONBOARDING_CLAMSCAN`: absolute path to the approved ClamAV `clamscan` executable with updated signatures and policies suitable for PDF/PNG/JPEG. Test clean, infected and scanner failure outcomes. No bytes are saved if scanning fails or detects malware.
- Runtime `ONBOARDING_MALWARE_SCAN` (optional, default `1`): set `0` to store uploads without the ClamAV scan (for example, a local machine without ClamAV). `ONBOARDING_CLAMSCAN` is then not required and every storage use logs a warning. Keep it on wherever real employee documents are uploaded.
- Runtime `ONBOARDING_RETENTION_DAYS`: approved JSON mapping of jurisdiction code to positive days for non-I-9 files. `ONBOARDING_I9_RETENTION_DAYS` is separate and limited to PR/US. Never use an example duration as legal policy. Review automated obligations, employment-triggered I-9 retention and legal holds before real files; the application does not infer these from document upload dates. I-9 evidence starts on legal hold; release it only after checking the approved policy.
- Runtime `ONBOARDING_I9_CURRENT_VERSION`: the approved current form version string, as shown on the form. Verification is a record of HR's actual inspection, not an eligibility determination by the software.
- Runtime `ONBOARDING_FILES_ENABLED=1` **only after** the preceding checks. Use synthetic files first. Download links expire after two minutes and still require authenticated, scoped access; configure reverse proxies not to log ticket query strings.

## Synthetic verification before release

1. In Settings → Onboarding RH, enable only the test countries, trades and requirements you have approved for the test. Configure a test employee's hiring context in Workforce Management → Document Upload, then apply the catalog and decide its conditionals. Reapplying preserves previous copies and decisions.
2. With an employee and a different scoped reviewer, check draft, submit, preview, comment, replacement and partial approval. For PR/US, check List A or both B and C and record inspection separately. Test that the uploader, subject, unrelated employee, another country and another tenant cannot approve or fetch the wrong evidence.
3. Record clearance with a separate Safety grant. Check the audit trail and that expired links and unavailable scanning fail closed. Retention is operator-driven via `POST /onboarding/retention/{country}/purge`; apply or release legal holds with `PUT /onboarding/retention/{country}/files/{document}/hold` and record the reason. The purge skips holds and excludes I-9 unless `include_i9=true` is expressly supplied by an operator with both scoped grants. Verify employment-triggered retention and required records before any I-9 purge. Do not enable real-document collection based on these instructions alone.

The catalog and onboarding workflow do not store complete national identifiers or payroll account numbers as scalar fields. Do not enter them in free text. Protected copies, where allowed, remain subject to the same encryption and approved retention requirements.
