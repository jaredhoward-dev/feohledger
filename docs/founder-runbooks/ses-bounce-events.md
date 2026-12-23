# Switch on SES bounce and complaint events (decisions §880)

The API side ships switched off. Until these steps are done, an extension email that bounces still reads as sent. They have not been run yet: they come from the AWS documentation (checked 2026-12-22).

**0. Sign-off first.** CISO or Security Analyst approves: a new public route authenticated by a static secret, and EventBridge handling an event that contains a recipient's address.

Do the steps in this order. Setting the configuration set (step 8) before steps 1 and 3 makes the extension email fail to send. The page would then say so, and the admin would tell the person by hand.

Everything is in the FeohLedger account, in the region SES sends from (`FEOH_AWS_SES_REGION`, `us-east-1` by default). Steps 1 to 6 belong in `infra/` as a reviewed Terraform change; console names are given so each can be checked.

1. **SES configuration set.** Name: `feohledger-prod`. Leave "Override account level settings" for the suppression list off. Turn on no open or click tracking.
2. **Event destination on that set.** Type: Amazon EventBridge. Event types: **Hard bounces** and **Complaints** only. EventBridge always means the account's default bus.
3. **VM role permission** (`infra/compute.tf`, statement `SendPlatformMail`). It allows `ses:SendEmail` on the identity only, and SES also checks the configuration set. Make this change in Terraform, not by hand: the next `terraform apply` would undo a hand edit. Add the set's ARN to `resources`:
   `arn:aws:ses:<region>:<account id>:configuration-set/feohledger-prod`
4. **EventBridge connection.** Name: `feohledger-email-events`. Authorization type: API key.
   - API key name: `X-Feoh-Email-Events-Key`
   - Value: make it in your own terminal with `openssl rand -hex 32`. The same value goes in step 7. Never paste it into a chat, an issue or a PR. If the connection is made with Terraform the value lands in the state file, so create the connection by hand and reference its ARN.
5. **API destination.** Name: `feohledger-ses-events`. Method: `POST`. Endpoint: `https://api.<platform domain>/api/email-events/ses`. Connection: the one from step 4.
6. **Two rules on the default bus,** each with the API destination as its target. Let the console create the target role, or give one trusted by `events.amazonaws.com` only `events:InvokeApiDestination` on that destination. Keep the default retry policy (24 hours, 185 attempts) and attach an SQS dead-letter queue. Two rules because only a bounce has a bounce type.

   Rule `ses-extension-bounced`, event pattern:

   ```json
   {
     "source": ["aws.ses"],
     "detail-type": ["Email Bounced"],
     "detail": {
       "bounce": { "bounceType": ["Permanent"] },
       "mail": { "tags": { "feohledger_kind": ["erasure_extension"] } }
     }
   }
   ```

   Input transformer, input path:

   ```json
   {
     "id": "$.id",
     "kind": "$.detail.eventType",
     "bounce": "$.detail.bounce.bounceType",
     "message": "$.detail.mail.messageId",
     "tags": "$.detail.mail.tags"
   }
   ```

   Input template (no quotes around the variables):

   ```
   {
     "id": <id>,
     "detail": {
       "eventType": <kind>,
       "bounce": { "bounceType": <bounce> },
       "mail": { "messageId": <message>, "tags": <tags> }
     }
   }
   ```

   Rule `ses-extension-complaint`, event pattern:

   ```json
   {
     "source": ["aws.ses"],
     "detail-type": ["Email Complaint Received"],
     "detail": {
       "mail": { "tags": { "feohledger_kind": ["erasure_extension"] } }
     }
   }
   ```

   Input path:

   ```json
   {
     "id": "$.id",
     "kind": "$.detail.eventType",
     "message": "$.detail.mail.messageId",
     "tags": "$.detail.mail.tags"
   }
   ```

   Input template:

   ```
   {
     "id": <id>,
     "detail": {
       "eventType": <kind>,
       "mail": { "messageId": <message>, "tags": <tags> }
     }
   }
   ```

   Check both in the EventBridge Sandbox with SES's sample events: the output must be valid JSON and hold no email address.
7. **Secret.** In `infra-secrets`, `feohledger/prod.sops.yaml`: `FEOH_SES_EVENTS_SECRET`, the value from step 4. The app refuses to boot on fewer than 32 characters.
8. **Configuration set name.** Same file: `FEOH_SES_CONFIGURATION_SET: "feohledger-prod"`. Then deploy; tenant migration 0190 has to be applied.
9. **Prove it end to end** in a test workspace:
   - Give a test member the address `bounce@simulator.amazonses.com`, with an open invoice of theirs so their own account deletion is deferred. Ask for the deletion as them, then extend it as an admin.
   - The Privacy page first says "Emailed to the person". Within a few minutes, after a reload, it says the email is not confirmed as sent, and the audit log has "Extension email to a person did not reach them".
   - Each admin of the workspace has one new notification, "Tell a person yourself: an extension email did not get through", and it opens the Privacy page (decisions §887). An admin who turned it off in their profile gets none.
   - Repeat with `complaint@simulator.amazonses.com` (same result, one notification each again) and `ooto@simulator.amazonses.com` (stays "Emailed").
   - If nothing changes, look at the rule's `FailedInvocations` metric and the dead-letter queue, then the API log for "SES events rejected". That line means the key differs, or is not set. The API answers `204` to a wrong key, so EventBridge counts it as delivered and does not retry.

**To switch off:** empty both settings and deploy. **To rotate the key:** change the connection and the sops value together. Events that arrive between the two are dropped.
