# Publish and test

Open **Publish** from Home or press ++6++. Choose **New AMQP** or **New Delivery Stream**. To start with the destination filled in, open **Topology → Tools → Publish test message**. Use a broker reserved for testing. Demo mode simulates publish confirmations. [Create a local RabbitMQ broker](local-docker.md)

1. Choose the exchange and routing key. For the default exchange, leave the exchange field blank and use the queue name as the routing key.
2. Choose JSON, text, or Base64 bytes and enter the payload. Optionally enter AMQP properties as a JSON object, including a nested `headers` object.
3. Choose **Review publish** and confirm the destination. Burrow reports the acknowledgement, a returned unroutable message, or a failure to confirm.

Choose **Publish a copy** in a captured message’s **Message tools** to start with its original payload and supported properties. A read-only profile disables publishing.

<details class="burrow-walkthrough">
  <summary>Watch an AMQP test publish</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/publish-message.webp">
      <img src="assets/walkthroughs/publish-message.gif" alt="Burrow opens the publisher from Topology, fills in a JSON payload and AMQP headers, and confirms the destination." width="1152" height="861" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">Simulated broker · Open Tools → Review → Confirm · <a href="assets/walkthroughs/publish-message.gif">Open full-size GIF</a></p>
  </div>
</details>

## Build a message catalog

Choose **Save to catalog** in either composer and enter a title, group, and description. Burrow saves the current payload, destination, and format options locally. AMQP drafts keep their properties and headers. Delivery Stream drafts also keep formatting, compression, batching, and pacing options. A draft can be incomplete while you work on it.

Filter the catalog by title, group, description, or routing key. Open a draft to load it into its composer against the active connection. Review the broker, exchange, routing key, and run limits before confirming. Opening, importing, or saving a draft never publishes it.

Use **Edit details** to rename a draft or move it to another group. Choose **Import** and select a collection file to add its entries as copies. To share drafts, choose **Export**, select a group or the whole catalog, and pick a new filename. Collection files can be up to 32 MiB and contain saved payloads and headers. Remove sensitive values before sharing. [Choose files and folders](file-picker.md)

The local catalog database sits beside your Burrow settings file and has the same basename with the suffix `.messages.sqlite3`. Open **Shared catalogs** in Publish to subscribe to team collections and copy entries into your own drafts. [Share message catalogs](shared-catalogs.md)

## Render a payload template

Turn on **Render payload template** in either composer. Templates apply to AMQP JSON or text bodies and Delivery Stream JSON or LSJ values. The destination and AMQP properties remain ordinary composer fields.

| Variable | Value |
| --- | --- |
| `{{uuid}}` | A UUID v4 |
| `{{timestamp}}` | The current UTC time in ISO 8601 format |
| `{{sequence}}` | The outbound message number, starting at 1 per run |
| `{{random}}` | An integer from 0 through 999,999,999 |
| `{{prompt:name}}` | A value entered during review, reused for that run |

In JSON, use `{"Id":{{uuid}},"Count":{{sequence}},"Note":"Test {{prompt:label}}"}`. Burrow JSON-escapes strings and preserves numbers used as whole values. In text, the values substitute directly. Repeated references within a message use the same value. Unknown variables and missing prompt values block publishing. A Delivery Stream run renders each outbound batch separately, including repeated batches. Confirmation sends the exact first payload shown in review. Preview text is capped at 32 KiB.

Saving a draft stores the template source and its opt-in flag. Prompt responses are entered again at review. Version 1 collection files continue to import with literal bodies. Exports containing templates use collection version 2.

## Publish Data Platform Delivery Stream messages

Choose **New Delivery Stream**. Enter a route such as `docs.events.v1`, then the target exchange, application ID, source, and environment for your test dataset. Check the generated routing key in **Review run** against the target exchange's bindings.

### Select a format

| Format | Payload to enter or import |
| --- | --- |
| NextGen JSON | A JSON record or batch with the `data-log` AMQP type |
| NextGen JSON (no Type) | The same JSON payload with no AMQP type |
| HDS data · LSJ | One JSON record per line |
| HDS data · JSON | A JSON record or batch |
| HDS schema · combined | A JSON object with `active` and `cold` templates |
| HDS schema · active | The active template |
| HDS schema · cold | The cold template |
| Audit log · JSON | An audit record or batch with a Create, Update, or Delete event |

Choose **Insert example** after picking the format. To use a local UTF-8 JSON or LSJ payload, choose **Load file**. For HDS data, include `DocumentId`, `Timestamp`, and `Data` in each record. For schema tests, use the templates expected by the target dataset. [Choose files and folders](file-picker.md)

### Set the headers and run limits

- **Gzip payload** compresses the body and sets its AMQP content encoding.
- **Request low latency** adds the Delivery Stream low-latency header. Audit records use their own event and correlation fields.
- **Use legacy version header** uses `version` for consumers that expect it. The default is `headerVersion`.
- **Records per message** splits a record import into batches. Leave it blank to preserve the batch.
- **Max messages per second** caps the RabbitMQ publish rate. Actual throughput also depends on how quickly RabbitMQ confirms each message.
- **Message limit** and **Duration** can be used together. The run ends at the first limit and repeats prepared batches if necessary.

Choose **Review run** to inspect the destination, generated properties, and first batch. Production destinations get an explicit production prompt. Confirm to start. **Stop** finishes the current acknowledgement and prevents another send. If a message fails to confirm, Burrow stops the run and reports how many messages were confirmed.

<details class="burrow-walkthrough">
  <summary>Watch a paced Delivery Stream run</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/delivery-stream-run.webp">
      <img src="assets/walkthroughs/delivery-stream-run.gif" alt="Burrow imports HDS line-separated JSON, sets a publish rate and batch size, then reviews and sends the messages." width="1152" height="861" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">The recording shows pacing and review on a simulated broker. Use the file browser when you choose Load file. <a href="assets/walkthroughs/delivery-stream-run.gif">Open full-size GIF</a></p>
  </div>
</details>

### Publish schemas and audit logs

For HDS schemas, select the combined format for both templates in one message or publish active and cold templates individually. For audit logs, choose an event and enter a correlation ID or let Burrow generate one. Burrow assigns timestamps and audit message IDs when it sends each message.

<details class="burrow-walkthrough">
  <summary>Watch HDS schema and audit publishing</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/delivery-stream-schema-audit.webp">
      <img src="assets/walkthroughs/delivery-stream-schema-audit.gif" alt="Burrow shows the selectable formats, composes an HDS template and an audit update, then inspects the captured audit record." width="1152" height="861" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">Simulated broker · Select a format → Review schema and audit fields → Inspect the capture · <a href="assets/walkthroughs/delivery-stream-schema-audit.gif">Open full-size GIF</a></p>
  </div>
</details>

## Inspect Delivery Stream captures

Enable **Delivery Stream mode** in the connection profile so **Topology** groups sources by dataset and **Monitor → Delivery** shows observed batch and record counts, queue backlog, and flagged messages.

1. Use an exchange tap or a native stream to inspect traffic while leaving the ingestion queue alone.
2. In **Stream** or **Sessions**, inspect the envelope, batch records, and validation warnings. Use the record arrows to move through the batch.
3. Search with filters such as `dataset=events environment=dev`, `type=hds-schema-active version=v1`, or `correlation=example-audit-change`.
4. Choose **Related** on captured HDS templates to compare or view related templates, or on audit batches to see the same correlation ID. Use **NDJSON** to export the selected record, a batch, or the visible batches.

<details class="burrow-walkthrough">
  <summary>Watch Delivery Stream inspection</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/delivery-stream-inspect.webp">
      <img src="assets/walkthroughs/delivery-stream-inspect.gif" alt="Burrow compares captured HDS templates, browses and exports a record, correlates audit events, and opens the Delivery monitor." width="1152" height="861" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">Simulated broker · Compare templates → Export NDJSON → Trace audit events → Monitor <a href="assets/walkthroughs/delivery-stream-inspect.gif">Open full-size GIF</a></p>
  </div>
</details>

[Inspect and monitor RabbitMQ](inspect.md)
