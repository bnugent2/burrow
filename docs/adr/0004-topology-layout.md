# ADR 0004 · Stable topology layout

## Decision

Lay out each vhost in its own lane. An iterative depth-first pass marks feedback edges and excludes them from longest-path layer assignment. Two barycenter sweeps order new lanes with name-based tie-breaking. Refreshes retain existing member order and reuse positions when separation permits. Textual builds layout in a background thread.

Route edges orthogonally through shared midpoints to keep the graph compact. Clip before rasterizing and omit labels that collide with other labels, nodes, or wires. Group more than 60 nodes of one type per vhost. Search or expand a group to reach individual objects.
