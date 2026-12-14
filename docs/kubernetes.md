# Kubernetes connections

Burrow uses `kubectl` with the kubeconfig and context selected in your profile. Your Kubernetes permissions determine which services, Secrets, and workloads you can see or forward.

After saving a Kubernetes profile, open it directly with `--profile` and `--kubernetes`.

```sh
burrow --profile dev --kubernetes
```

## Discover and connect

1. Open **Settings → Kubernetes** and choose a kubeconfig context. If your team uses **Plato** or **tmx-cluster**, enter the cluster name and let the selector update your context.
2. Choose **Discover**. After a Plato selection, Burrow runs it for you: an untouched `default` namespace becomes `rabbitmq`, so Discover looks there. Change the namespace, or clear it to search every namespace. When exactly one RabbitMQ service is found, Burrow selects it; otherwise choose the service, or enter the AMQP and Management resource and port manually.
3. If the profile reads credentials from Kubernetes, set the Secret name and the two keys. Selecting a service fills a blank Secret with `<service>-default-user` (the RabbitMQ Cluster Operator's name) when that Secret exists in the namespace. Burrow reads only the configured Secret.
4. Discovery uses the plain AMQP and Management ports. To use the TLS ports, set the AMQP URL to `amqps://` or the Management URL to `https://` before you discover or pick the service. Port forwards connect to `127.0.0.1`, which broker certificates rarely cover, so HTTPS may fail certificate verification.
5. Choose **Connect via Kubernetes**. Burrow forwards to local loopback ports and closes the forwards when you switch brokers or quit.
4. Choose **Connect via Kubernetes**. Burrow forwards to local loopback ports and closes the forwards when you switch brokers or quit.

Use **Save profile** to keep these settings. In the Plato selector, use the default ecosystem or choose `--lz1` or `--lz2`.

## Forward ports for local development

**Tunnel only** in Settings opens a standalone forward. Use **AMQP**, **Management**, or both as needed.

```bash
burrow tunnel --profile dev --forward both
burrow tunnel --profile dev --forward management --management-local 15672
burrow tunnel --profile dev --forward amqp --exec -- python -m my_service
```

TLS stays enabled for AMQPS and HTTPS. The tunnel reports the original hostname for your client's certificate validation. Forwards close when the child command exits. With a configured Secret, Burrow passes credentials to the child through environment variables.

Run `burrow credentials --profile dev --show` only when you want the configured credentials written to stdout. **Monitor → Kubernetes** reports pods and resource usage when available, plus endpoint readiness for supported Services.
