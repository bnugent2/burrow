# Save and replay captures

## Enable local history

1. Open **Settings → Preferences** and choose **Browse…** next to **Capture database**.
2. Choose a folder, enter a filename such as `messages.sqlite3`, and select **Use filename**.
3. Choose **Save preferences**, then [open a message source](inspect.md#watch-and-inspect-messages). Burrow saves deliveries from that capture as they arrive.

For a single launch, use `burrow --database ./messages.sqlite3`. To turn off persistence on future launches, clear the field and save. Capture databases contain raw payloads and properties. Keep the database private, even if you mask fields in Query.

## Find and replay a delivery

1. Press ++3++ to open **Sessions**. Select the capture by source and UTC start time, then choose **Open session**. Use **Refresh** if a new capture is missing.
2. Enter a search such as `invoice` or `json.order.region="North QLD"`. Use **Previous** and **Next** to page through matches.
3. Select a delivery to read its body and properties. Use **Message tools** to [compare it with a baseline](inspect.md#compare-messages).
4. Choose **Replay** to step through every match from the beginning at a fixed pace. **Stop replay** stops playback at the current row. Playback stays in the local inspector. To send a delivery to RabbitMQ, open **Message tools → Publish a copy**, review the destination and body in Publish, and confirm separately.

<details class="burrow-walkthrough">
  <summary>Watch a saved capture replay</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/saved-sessions.webp">
      <img src="assets/walkthroughs/saved-sessions.gif" alt="The Sessions view opens a saved capture, searches for an invoice, and replays the matching deliveries." width="1152" height="820" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">The replay uses a capture from Demo mode. <a href="assets/walkthroughs/saved-sessions.gif">Open full-size GIF</a></p>
  </div>
</details>

To analyze a capture in [Query](query.md#choose-a-source), note its session ID and choose the matching saved session. To remove local history, select a capture and choose **Delete**, or choose **Delete all** and review the confirmation. Stop any active capture before deleting it or clearing the database.
