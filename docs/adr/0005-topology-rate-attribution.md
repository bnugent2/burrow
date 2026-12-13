# ADR 0005 · Estimating binding traffic

## Decision

Keep Management API traffic separate from structure. Read queues and exchanges for direct rates and fall back to nonnegative counter deltas if the broker omits a rate field. Smooth new samples with an exponential moving average and distinguish aggregate from individual objects at overview zoom.

Estimate per-binding traffic by splitting destination publish rates across incoming links and a queue’s deliver/get rate across consumer links. Animate active consumer links and label edge traffic as estimated. Include the default exchange’s implicit queue bindings. A definitions snapshot shows structure alone.

RabbitMQ 4.4 documents pagination for queues and exchanges and vhost scoping for the resource endpoints. Bindings and consumers use the vhost-scoped list endpoints. Burrow encodes vhost path segments, verifies TLS by default, and sends only GET requests with redirects disabled. [RabbitMQ 4.4 HTTP API reference](https://www.rabbitmq.com/docs/http-api-reference)
