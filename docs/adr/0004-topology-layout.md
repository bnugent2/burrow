# ADR 0004 · Stable topology layout

## Decision

Lay out each vhost in its own lane. An iterative depth-first pass marks feedback edges and excludes them from longest-path layer assignment. Two barycenter sweeps order new lanes with name-based tie-breaking. Refreshes retain existing member order and reuse positions when separation permits. Textual builds layout in a background thread.

Route edges orthogonally through shared midpoints. Clip before rasterizing and omit labels if their cells collide with other labels, nodes, or wires. This uses less space than giving every binding a dedicated lane. Group more than 60 nodes of one type per vhost and expose search and expansion when users need individual objects.
