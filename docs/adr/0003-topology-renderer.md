# ADR 0003 · Terminal topology renderer

## Decision

Use Textual 8.2.8’s line API with Rich Strips. Keep layout, rate attribution, rasterization, and particle sampling independent of Textual. Cache static rows and rebuild the rows affected by activity. Use terminal colors and glyphs so the renderer works without an image protocol. Update the palette when the theme changes.

A Mermaid renderer cannot deliver per-frame camera and hit testing control. Plotting libraries and image-based widgets introduce portability issues on terminals without an image protocol. Burrow uses half blocks for halos, Braille for orthogonal edges and particles, and cell-resolution boxes, text, and fill bars for nodes.

## Verification

Checked `Widget.render_line`, region refresh, `Strip`, mouse content coordinates, theme watches, timers, and workers against the installed Textual source and Pilot. See the [Textual line API](https://textual.textualize.io/guide/widgets/#line-api).
