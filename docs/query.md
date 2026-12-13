# Query messages

Press ++8++ or choose **Query** to run read-only DuckDB SQL over RabbitMQ captures.
Press **Run SQL** or ++ctrl+enter++ when the terminal supports that shortcut.

## Run your first query

1. [Open a saved capture](sessions.md#find-and-replay-a-delivery) and note its session ID. In **Query**, pick the corresponding **Saved** source. Choose **Reload** if a recent capture is missing.
2. In the editor, enter `SELECT message_id, routing_key FROM messages ORDER BY message_id LIMIT 20` and choose **Run SQL**.
3. Focus the results and press ++enter++ on a row to inspect it. Keep `message_id` in the SELECT list to pin the message as a baseline or compare it with a message from another capture.
4. Open **Queries** to save the statement and column layout for another run. [Compare messages](inspect.md#compare-messages)

<details class="burrow-walkthrough">
  <summary>Watch a masked query</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/query-capture.webp">
      <img src="assets/walkthroughs/query-capture.gif" alt="The Query editor runs a SELECT over a saved capture, shows redacted email addresses, and opens the result export dialog." width="1152" height="773" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">The recording uses a local capture with sample orders. <a href="assets/walkthroughs/query-capture.gif">Open full-size GIF</a></p>
  </div>
</details>

## Choose a source

- **Saved session** reads the SQLite capture through the last message present when the
  query starts. Older captures can have blank vhost or stream offset values.
- **Queue** requires an explicit **Snapshot**. Burrow samples up to 100 ready messages and
  requeues them. This can change queue order and redelivery counts. Read-only profiles
  cannot take queue snapshots.
- **Native stream** supports **Follow** from `first`, `last`, `next`, a numeric offset,
  a relative time such as `5m`, or an ISO timestamp with a timezone.
  Run SQL again to refresh manually. Set an interval in **Settings → Preferences** for automatic
  refresh. The buffer keeps up to 10,000 messages or approximately 100 MiB by default. The
  oldest messages are dropped first. A message that exceeds the entire byte budget is skipped.
  The buffer status shows its size and the number dropped.

## Build a query without SQL

1. In **Query**, select a saved session, a queue snapshot you have already approved, or a native stream you are following. Choose **Builder** to open a separate tab.
2. Choose **Fields**. For example, select `payload_json` and enter `/customer/region` in the JSON Pointer field. Name the output `region` and choose **Apply**. Use **Operation** for lowercase, uppercase, text length, or numeric conversion.
3. Choose **Filters**. Select **Equals**, choose `routing_key`, and enter `order.paid`. The value picker offers a few unmasked examples when the capture contains them. Add another filter to require both conditions.
4. Choose **Group** and add **Count rows**. The selected fields become group keys, so this counts paid orders per region. To edit an existing field, filter, or aggregate, pick it from the first list in its form. Use **Remove** to delete it from the query.
5. Choose **Sort / limit** to sort by an output column and optionally cap the number of rows. The grid refreshes after you apply changes. Use **Preview** to rerun on demand. Stream refresh follows the existing Query preference.
6. Use **Queries → Save named** to keep the steps and result layout. Open the saved query from **Queries** on any compatible source. Use **Export** to choose the format, file, and row scope.

The generated SQL stays above the grid. **Open as SQL** copies it into an editable SQL tab so you can keep working with the original Builder tab. Preview and export use bound filter values and the same query engine, row and memory limits, and masking settings as the SQL workbench. Field and value suggestions always apply workspace and message-declared masks.

## SQL and results

```sql
SELECT message_id, timestamp, routing_key,
       payload_json->>'$.customer.region' AS region
FROM messages
WHERE routing_key = 'order.created'
  AND payload_json->>'$.customer.region' = 'AU'
ORDER BY timestamp DESC
```

| Column | SQL type | Meaning |
| --- | --- | --- |
| `message_id` | BIGINT | Local capture row identifier or position in the current buffer |
| `timestamp` | TIMESTAMPTZ | UTC time when Burrow received the delivery |
| `source` | VARCHAR | Source kind and name |
| `vhost` | VARCHAR | Broker virtual host when available |
| `exchange`, `routing_key` | VARCHAR | Original routing metadata |
| `stream_offset` | BIGINT | RabbitMQ `x-stream-offset` header when present on a stream delivery |
| `redelivered` | BOOLEAN | RabbitMQ redelivery flag when available |
| `properties`, `headers` | JSON | AMQP properties and headers as separate objects |
| `payload_size` | BIGINT | Body size in bytes before decoding |
| `decoded_text` | VARCHAR | Successfully decoded UTF-8 body, with masks applied |
| `payload_json` | JSON | Parsed JSON body, with masks applied |
| `decode_status` | VARCHAR | `json`, `text`, `empty` or `undecodable` |

Choose **Schema** for the workbench reference. **Columns** accepts the visible result column
numbers in order. Omit a number to hide that column, or clear the field to show every column.
The same dialog supports one sort column and one case-insensitive contains filter. Press
++enter++ in the results to inspect a row. Include the local `message_id` for the full captured
message projection.

### SQL autocomplete

Start typing a keyword, a common DuckDB function, `messages`, or a column to see
suggestions beside the caret. Press ++ctrl+space++ or ++f4++ to open the list
manually. Use ++up++ and ++down++ to choose, ++tab++ or ++enter++ to insert, and
++esc++ to dismiss. Turn off **Automatic SQL completion** under
**Settings → Preferences** to use manual completion only.

After `payload_json->>`, `headers->>`, or `properties->>`, the editor offers
field names from a bounded sample of the selected source. It inserts a quoted
JSON Pointer, including the escapes required for slashes, tildes, and apostrophes
in field names. The same completion works in the path argument to
`json_extract` and `json_extract_string`. The sample is masked before fields are
discovered, and the editor retains field names only. Cached samples refresh on
demand after 30 seconds or when you choose **Reload**.

### SQL diagnostics

The editor checks SQL after 500 ms without edits. Change the delay or turn off
**Automatic SQL checks** in **Settings → Preferences**. Press ++f9++ for a
manual check in either mode. Errors are underlined and marked with `!` beside
the line number. Warnings use `?`. The problems panel describes the issue.

Press ++f8++ or choose **Next** to jump between problems. For a suggested
spelling correction, choose **Apply fix** to replace the highlighted identifier.
The edit can be undone. If DuckDB provides no reliable position, the editor
highlights the statement.

Checks parse and bind against an empty workbench schema inside the SQL sandbox.
They never run the query. A literal JSON path missing from the masked sample is
a warning because the path may exist in other messages. Checks can cover multiple
statements in the editor. **Run SQL** accepts one statement.

### Tabs, execution and plans

Use **+** to open a SQL tab, **Rename** to title it, and **Close** to remove it.
With the tab strip focused, use the arrow keys to switch tabs. An asterisk
marks edits that have yet to be saved as a named query. Closing a dirty tab
asks before discarding its draft. Open tabs and their drafts are restored from
the local `settings.query-tabs.json` file by default. Turn off **Restore SQL
tabs** in **Settings → Preferences** to opt out. The draft file contains SQL as
entered, so avoid pasting secrets into the editor.

**Run SQL** runs the selection if there is one, or the statement at the caret.
The editor shows the target's line range, and its columns for a single line. Select or point to a single
statement. Automatic stream refresh reruns the last statement sent to the live
buffer, even if the caret moves. Switching tabs clears the shared results pane.

**Format** starts top-level clauses on new lines and preserves token spelling,
comments and literals. DuckDB validates the syntax before any edit is made.
Undo the formatting with ++ctrl+z++. **Plan** opens an unoptimised DuckDB
plan for the same target as **Run SQL**. The plan uses an empty workbench
schema and the SQL sandbox. It shows the operators DuckDB would use without
reading captures or executing the query.

**Queries** opens recently run SQL or saves a named query with its layout. Queries are stored
in a local `settings.queries.json` file next to your settings. SQL and filter text are stored
as entered, so avoid pasting secrets into either.

Burrow runs one SELECT at a time on a background worker with external file and network
access disabled, extension loading and downloads disabled, and configuration locked. The
defaults are 30 seconds, 10,000 result rows and 512 MB of DuckDB buffer memory. The grid has an
additional 16 MiB result size cap. **Cancel** interrupts a running query. These restrictions are
for local workbench SQL. DuckDB's buffer budget covers its buffer manager.

## Masking

In **Settings → Preferences**, set **Query mask rules**. Use a JSON array of rules like this one.

```json
[
  {"target":"json","path":"/customer/email"},
  {"target":"header","path":"authorization"},
  {"target":"property","path":"correlation_id","action":"hash"},
  {"target":"column","path":"routing_key"}
]
```

JSON paths are JSON Pointers. Use `~1` for a slash and `~0` for a tilde in a key. Header and
property names are case-insensitive. Redaction replaces structured values with
`[redacted]`. The optional `hash` action on JSON fields, headers and properties replaces
values with a SHA-256 digest of their canonical JSON. Column masks use SQL `NULL` to preserve
column types. Masking either body column hides both representations.

Messages can add JSON Pointer paths using an `x-burrow-mask` header containing an array,
such as `["/customer/email"]`. A message can only add masks. An invalid declaration hides its
body. You can disable declarations or on-screen masking in Settings. Query masks apply to
the workbench and its exports. Treat raw SQLite captures, publish drafts, and batch exports
as potentially containing the original values.

## Export

Choose **Export**, choose a filename with **Browse…**, and use `.csv`, `.jsonl` or `.parquet`. All
formats honour the visible columns, their order and the current column filter. CSV
neutralises formula-like strings by default. Duplicate result names receive numeric suffixes.

**Current result** exports the rows in the grid and reports truncation. If masking was off
on screen, Burrow reruns the query with masking enabled. This can change which rows match.
**All matching rows** reruns the query against the same frozen stream or queue snapshot, or
the saved session through its original position. It bypasses the grid row cap and still
applies the query timeout and DuckDB memory budget. Deleting the saved session makes reruns
unavailable. Exports always use the configured masks.
