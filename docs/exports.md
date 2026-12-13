# Export messages

## Export from a queue or stream

1. Open **Exports**. Filter by name, highlight a queue or stream, and choose **Toggle** to select it. **All shown** selects the targets in the filtered list.
2. For each highlighted target, set **Limit**, **Idle (s)**, and, for streams, **Offset**. Choose **Set target options** to apply the values to that row. Use `first` to start with retained history, or `next` to wait for new deliveries.
3. Choose **Browse…** beside **Output directory**. Set the number of parallel **Workers** and pick **JSON**, **Gzip**, or **ZIP**. Turn on **Split by routing key** to write each key to its own group.
4. Choose **Start export**, review the targets, and confirm. Each run creates a new `burrow-…` folder. Check the per-target counts and statuses before using the files.

Queue exports hold deliveries and requeue them when the reader closes. This can affect delivery order and redelivery counts. For quorum queues, requeueing can also trigger configured delivery limits. Use a native stream where available when you need an offset-based export.

**Pause dispatch** lets active targets finish before starting more. **Cancel** finalizes partial output. Turn on **Require successful decoding** to stop a target on an undecodable body and halt further dispatch. Active workers may still finish. Export files can contain raw message data. For an export that applies masks, use [Query on a saved capture](query.md#export).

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

Enter a size such as `64 MiB` in **Max uncompressed file size**. Burrow writes numbered parts and applies the limit before compression, including to each member of a ZIP archive. If a single message exceeds the limit, Burrow preserves it in its own flagged part. Routing-key groups rotate independently. Enter `0` to disable rotation.

## Run a saved plan

Choose **Save export plan…** and pick a new file to save the targets and options as JSON. Inspect the targets without exporting, then pass `--yes` to confirm the run and any requeue effects.

```bash
burrow --profile dev --kubernetes --plan ./dump/export-plan.json --inspect
burrow --profile dev --kubernetes --plan ./dump/export-plan.json --yes
```
