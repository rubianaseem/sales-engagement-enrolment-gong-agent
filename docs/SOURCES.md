# Sources and inspiration

Primary sources read while building (14 Nov 2026). Only behaviour from these pages is described as "verified". Everything else is labelled "modelled on".

- Outreach, Common patterns, Add Prospects to Sequences: enrolment creates a `sequenceState` with prospect, sequence and mailbox relationships. The response state is `active`, and other values include pending, finished, paused, disabled, failed, bounced and opted_out. https://developers.outreach.io/api/common-patterns/
- Outreach, Making requests: the API implements JSON:API 1.0, and requests without the `application/vnd.api+json` content type get 415. Page limits are capped at 1000, and collection responses carry `links`. https://developers.outreach.io/api/making-requests/
- Outreach, Getting started: limited per user to 10,000 requests per hour. Responses carry X-RateLimit-Limit, X-RateLimit-Remaining and X-RateLimit-Reset (aliased as Retry-After), and going over returns 429 with error id `rateLimitExceeded`. Covers OAuth app setup and scope format. https://developers.outreach.io/api/getting-started/
- Salesloft, Create a cadence membership: `POST /v2/cadence_memberships`. `person_id` and `cadence_id` are required query parameters, and `user_id`, `step_id` and `task_id` are optional. You can't add a person on behalf of a teammate unless the cadence is a team cadence, the teammate owns it, or they have the Personal Cadence Admin permission. The response includes `currently_on_cadence` and `current_state` (processing, staged, active, scheduled, pending, completed, removed, ...). https://developers.salesloft.com/docs/api/cadence-memberships-create/
- Salesloft, Rate limits: 600 cost per minute at team level, shared across integrations. Uses the x-ratelimit-endpoint-cost and x-ratelimit-remaining-minute headers, extra cost for page numbers over 100, and recommends a cursor poller on `updated_at`. https://developers.salesloft.com/docs/platform/api-basics/rate-limits/
- Gong public API v2 reference (OpenAPI spec served by the in-app documentation at Settings > API): `POST /v2/calls/extensive` and `POST /v2/calls/transcript`, `records.cursor` pagination ("repeat the API call with the cursor value ... All other request inputs should remain the same"), 3 calls per second and 10,000 per day, 429 with Retry-After, party `affiliation` of Internal, External or Unknown, sentence start and end in milliseconds, tracker occurrence `startTime` in seconds, and scopes `api:calls:read:extensive` and `api:calls:read:transcript`.
- Gong Help, Manage API keys: a tech admin creates keys under Admin center > Settings > API with an optional TTL and Trusted IPs. https://help.gong.io/docs/receive-access-to-the-api

Modelled, not verified (labelled in code too):

- The list and filter parameters used to reconcile: Outreach `filter[prospect][id]` and `filter[sequence][id]` on `/sequenceStates`, and Salesloft `person_id` and `cadence_id` on `GET /v2/cadence_memberships`.
- The Salesloft 429 response and `Retry-After` header, the `{"data": ...}` envelope on the Salesloft create response, and the status codes for permission failures (403 in the mock).
- Whether either API rejects a second identical active enrolment. The mocks accept it (worst case), so the client prevents it.

Public posts seen while monitoring (text only, linked material not inspected):

- https://x.com/killix/status/2087602275128582634: "gong transcripts in, doc drafts out, fine. crm field updates is a different thing." In my version, Gong output becomes CRM proposals only, behind approval.
- https://x.com/JohnMRoman/status/2092605986091737157: the same outbound email arrived three times in one minute from three addresses. That's the identity dedupe and double-enrolment problem this repo measures.

GitHub repos seen (descriptions and licence metadata only, no code read or reused): supaglue-labs/supaglue (MIT, a unified integration layer, which is the idea behind the adapter interface), ksindi/gong-client (MIT), thechrisoshow/outreach (MIT).

The starting brief was my roadmap item "Sales engagement APIs: auto-enrol scored leads into Outreach/Salesloft and pull Gong call data back". No code was copied from any other project.
