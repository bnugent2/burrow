# Export messages

Open **Exports**, select the queues or streams, and set the message limit, idle timeout, and stream offset per target. Choose an output directory and plain JSON, gzip, or ZIP. **Split by routing key** writes separate groups. **Pause dispatch** lets active targets finish, and **Cancel** finalizes partial output.

Queue exports hold deliveries and requeue them when the reader closes. This can affect delivery order and redelivery counts. For quorum queues, requeueing can also trigger configured delivery limits. Use a native stream where available when you need an offset-based export.

## Rotate large files

<details class="burrow-walkthrough">
  <summary>Watch an export with file rotation</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/batch-export.webp">
      <img src="assets/walkthroughs/batch-export.gif" alt="The Exports view selects multiple targets and sets an uncompressed file size limit before running the export." width="1152" height="820" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">Demo mode · Select targets → Set the file size limit → Run export · <a href="assets/walkthroughs/batch-export.gif">Open full-size GIF</a></p>
  </div>
</details>

Enter a size such as `64 MiB` in **Max uncompressed file size**. Burrow writes numbered parts and applies the limit before compression, including to each member of a ZIP archive. If a single message exceeds the limit, Burrow preserves it in its own flagged part. Routing-key groups rotate independently.

## Run a saved plan

**Save export plan** writes the settings to JSON. Inspect the targets first, then run the plan headlessly.

```bash
burrow --profile dev --kubernetes --plan ./dump/export-plan.json --inspect
burrow --profile dev --kubernetes --plan ./dump/export-plan.json --yes
```
