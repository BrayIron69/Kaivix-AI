# Kaivix Lab · new inbound leads

This integration is off by default. The running service must have its own Zoho authorization. Connecting Zoho to a chat does not grant the Render process that access.

## What changes when enabled

- A new Kaivix lead inserted by the API, chat or Bray is queued in PostgreSQL. No existing lead table is scanned or imported. Phone-only conversations use the conversation or call ID. They do not need a fabricated email.
- The worker waits 90 seconds from first capture so subsequent messages can supply more fields before the first attempt. A number shared across calls does not merge those callers. Each accepted request creates one lead. Sending is create-only. Later corrections after delivery need manual review in Zoho.
- The destination is the Kaivix Lab Leads module, checked against the organization's CRM ID before sending. Company and Last Name are required on the Standard layout. Missing values are marked “Not provided”. Review those entries before outreach.
- Internal history and pending deliveries use PostgreSQL. Zoho receives contact details and a generic description. No transcript, internal score, OAuth token or calendar record is copied into the lead. The standalone website form posting to HubSpot is outside this backend and needs separate routing.

## Deployment checklist

1. Confirm the correct Render service and preserve any data created since the last deploy. Verify the Postgres connection in isolation. Set DATABASE_URL using the intended internal connection string. Internal_DATABASE_URL is a different variable. Do not store secrets in Git, chat or logs.
2. Create or use a dedicated Kaivix-only Zoho OAuth client. Authorize only ZohoCRM.org.READ and ZohoCRM.modules.leads.CREATE. Verify the data center, organization ID and API access. Set KAIVIX_ZOHO_DC to the supported account domain suffix (for example com for accounts.zoho.com). Use Render secrets for KAIVIX_ZOHO_CLIENT_ID, KAIVIX_ZOHO_CLIENT_SECRET and KAIVIX_ZOHO_REFRESH_TOKEN.
3. Run tests with no production credentials. The optional test uses a disposable local PostgreSQL server and a session-only temporary table. Set KAIVIX_TEST_PG_DSN only to a dedicated local test database. Run python -m pytest tests/test_kaivix_zoho.py -q. Do not use a production DATABASE_URL for tests.
4. Release the reviewed code with KAIVIX_ZOHO_ENABLED=1 only when the credentials and database are ready. A failed organization or database check prevents startup. Test one authorized synthetic email lead, one phone-only call simulation, a repeat and a correction. Compare the delivery states with the actual Kaivix Leads view. Confirm that no unintended notifications or workflows fired.
5. Monitor the database with SELECT state, count(*) FROM kaivix_zoho_delivery GROUP BY state. Check for overdue pending rows, review rows and stale sending rows. Delivery is asynchronous. A 200 on /health does not confirm CRM delivery.

## Failure handling

Authentication and rate-limit responses to a create get at most three attempts. Ambiguous network failures, duplicates, unexpected responses and interrupted sends go to review. Check Zoho first before any manual retry. Do not blindly replay the queue. Clear reviewed personal data after resolving it under the business's retention policy. Sent payloads are cleared automatically. For rollback disable KAIVIX_ZOHO_ENABLED and keep PostgreSQL connected. Pending entries remain until the worker is enabled again.

## Website and voice checks before launch

Deploy the backend before switching the homepage form. Use synthetic contacts in staging.
The website stores the visitor's message in dashboard notes. Zoho receives the contact
fields and a reminder to check the notes. A 202 response confirms local acceptance only.

1. Submit a new form inquiry. Repeat it and verify one pending delivery and one note.
2. Before dispatch, submit “Take me off your list” with the same address. Verify that
   the matching form entry moves to `review_opt_out` and stays there on a retry.
3. Check `review_opt_out` manually before any outreach. A public form does not establish
   identity. The hold applies only to the matching form delivery. It cannot recall
   an in-flight request or change an existing Zoho record. Review other channels separately.
4. In a test voice session, say “Do not email old@example.com, use new@example.com instead.”
   Check the transcript and extracted address. Say “Take me off your list” and confirm
   that the next turn creates no new delivery. Record any transcription mistakes separately.

Set `KAIVIX_TEST_PG_DSN` only to a disposable loopback PostgreSQL database. Run
`python -m pytest tests/test_website_inquiries.py tests/test_kaivix_zoho.py` to include
the temporary-table checks. Leave production credentials out of the test environment.

## API references

- [Organization identity](https://www.zoho.com/crm/developer/docs/api/v8/get-org-data.html)
- [Creating records](https://www.zoho.com/crm/developer/docs/api/v8/insert-records.html)
- [Refreshing authorization](https://www.zoho.com/crm/developer/docs/api/v8/refresh.html)
