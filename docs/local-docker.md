# Local RabbitMQ with Docker

Burrow can create a persistent development broker and connect to it from the same screen. Start Docker Desktop or a local Docker Engine first.

## Create the broker

1. Open the setup wizard and choose **Docker**, or go directly to **Settings → Connection → Local Docker broker**.
2. Review the name, RabbitMQ image, username, virtual host, and host ports. Leave the password blank to generate one, or enter your own.
3. Choose **Create and connect**. Burrow pulls the image if needed, saves a connection profile, and waits for RabbitMQ to start.

Management and Streams are enabled. The default ports on `127.0.0.1` are **5672** for AMQP, **15672** for Management, and **5552** for Streams. Pick different ports if another local broker already uses them. The default image is `rabbitmq:4.4-management`. [RabbitMQ Docker image](https://hub.docker.com/_/rabbitmq)

Open <http://127.0.0.1:15672> with the default configuration. Choose **Credentials** in the Docker dialog to reveal the saved username and password. Use the configured Stream port in a native Stream client.

## Manage a broker

Use **Status**, **Start**, **Stop**, or **Restart** with the saved container name. Burrow manages containers it created. Stopping or restarting keeps broker data in its named Docker volume. Closing Burrow leaves the broker running. Choose **Connect** to open a running broker using its saved profile.

Host ports, image, and initial defaults are set at creation. To try different settings alongside the current broker, create one with a new name and free ports.

## Use the CLI

```bash
burrow local create --name dev-rabbit --amqp-port 5673 --management-port 15673 --stream-port 5553
burrow --profile dev-rabbit
burrow local status --name dev-rabbit
burrow local stop --name dev-rabbit
burrow local start --name dev-rabbit
burrow local restart --name dev-rabbit
```

Add `--vhost PATH`, `--user USER`, or `--image IMAGE` to create with different defaults. To supply a password from an environment variable, use `--password-env NAME`. Add `--make-default` to use the new profile at launch. Use `burrow local --config PATH create …` to save it in a different settings file.

`burrow local credentials --name dev-rabbit --show` explicitly writes the saved credentials as JSON to stdout.
