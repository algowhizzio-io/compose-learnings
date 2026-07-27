# Docker Zero to Hero — Day 11

This two-hour practical builds a four-service application with Docker Compose:
a Flask web application, PostgreSQL, Redis, and RabbitMQ.

## Learning objectives

By the end of the lab, students can:

- build one service from a Dockerfile and use images for its dependencies;
- use Compose service names for DNS-based discovery;
- separate public-facing and private container networks;
- use health checks and health-based startup ordering;
- distinguish disposable cache data from persistent database/queue data;
- inspect a container memory limit; and
- diagnose common multi-container failures.

## Architecture

Think of the stack as a restaurant:

- **Web** is reception. It accepts requests and directs the work.
- **PostgreSQL** is the kitchen or permanent records room.
- **Redis** is the ready-food counter or frequently used result shelf.
- **RabbitMQ** is the delivery/order queue.

```text
External user
      |
localhost:5000
      |
frontend network
      |
     web
      |
 backend network
   |     |      |
  db   cache   queue
```

The actual path is:

```text
Host -> published web port -> web container -> backend network -> dependency
```

Only `web` publishes a host port. `db`, `cache`, and `queue` are not directly
available to the host. These are two separate controls:

- Network separation prevents frontend-only containers from discovering or
  reaching the database because `db` is not attached to `frontend`.
- Omitting `ports` prevents the host or external users from directly accessing
  PostgreSQL.

The web service joins `frontend` and `backend`. Each dependency joins only
`backend`. Therefore, a container attached only to `frontend` can resolve
`web`, but cannot resolve `db`, `cache`, or `queue`.

## Services

| Service | Image/build | Networks | Published port | Persistence |
|---|---|---|---|---|
| `web` | Local `web/Dockerfile` | frontend, backend | `5000:5000` | None |
| `db` | `postgres:16` | backend | None | `db_data` |
| `cache` | `redis:7` | backend | None | None (disposable) |
| `queue` | `rabbitmq:3-management` | backend | None | `queue_data` |

Internal connections use service names, not `localhost`:

```text
DATABASE_URL=postgresql://postgres:postgres@db:5432/appdb
REDIS_URL=redis://cache:6379/0
RABBITMQ_URL=amqp://guest:guest@queue:5672/
```

The simple credentials are intentional for this isolated classroom lab.
Production credentials belong in Docker secrets or protected environment
files, never in source control. The RabbitMQ management plugin is present, but
its port is deliberately not published.

RabbitMQ stores asynchronous jobs until a worker or consumer retrieves and
processes them; RabbitMQ does not process application jobs itself. In this
exercise, `/queue-check` verifies that web can connect and declare a queue.
Implementing a worker is outside the current lesson.

## 1. Validate and start

Use Compose v2 (`docker compose`), not the legacy `docker-compose` command.

```bash
docker compose config
docker compose up -d --build
docker compose ps
```

Short-form `depends_on` controls startup order but does not prove readiness.
This project uses long-form `condition: service_healthy`, so Compose waits for
all three dependency health checks before starting web. This does not guarantee
that a dependency will remain healthy throughout application execution, so the
application also retries short operations and returns controlled HTTP 503
errors.

## 2. View logs

```bash
docker compose logs
docker compose logs web
docker compose logs db
docker compose logs cache
docker compose logs queue
docker compose logs -f web
```

## 3. Test the application

```bash
curl http://localhost:5000/
curl http://localhost:5000/db-check
curl http://localhost:5000/cache-check
curl http://localhost:5000/queue-check
```

Expected successful responses include:

```json
{"service":"web","status":"ok"}
{"db":"connected","result":1}
{"cache":"connected","value":"pong"}
{"queue":"connected"}
```

If a dependency becomes unavailable, its check returns HTTP 503 and a
sanitized message. Passwords and connection URLs are not logged or returned.

## 4. Test internal DNS

Python slim images do not include `ping`, so use Python's standard library:

```bash
docker compose exec web python -c "import socket; print(socket.gethostbyname('db'))"
docker compose exec web python -c "import socket; print(socket.gethostbyname('cache'))"
docker compose exec web python -c "import socket; print(socket.gethostbyname('queue'))"
```

## 5. Inspect network isolation

The Compose project name is fixed as `day11-stack` by the top-level `name`
field. In projects without that field, run `docker compose ls`; Compose usually
derives the name from the directory, or you can set one with `-p`.

```bash
docker compose ls
docker network ls
docker network inspect day11-stack_frontend
docker network inspect day11-stack_backend
```

Prove frontend DNS isolation with temporary containers:

```bash
docker run --rm --network day11-stack_frontend busybox nslookup db
docker run --rm --network day11-stack_frontend busybox nslookup cache
docker run --rm --network day11-stack_frontend busybox nslookup queue
docker run --rm --network day11-stack_frontend busybox nslookup web
```

The first three lookups should fail; `web` should resolve. An HTTP request to a
database port is not a valid database-connectivity test. For a TCP test, use a
tool such as netcat with the dependency's actual protocol port.

## 6. Inspect the memory limit

```bash
WEB_ID=$(docker compose ps -q web)
docker inspect "$WEB_ID" --format '{{.HostConfig.Memory}}'
```

Expected output is `268435456` bytes (256 MiB). This lab uses Compose v2's
`mem_limit: 256m`, which maps directly to the container host configuration.

## 7. Prove PostgreSQL persistence

The Flask application implements both `POST /records` and `GET /records` in
`web/app.py`. Create and read a record:

```bash
curl -X POST http://localhost:5000/records
curl http://localhost:5000/records
```

Recreate only the database container without deleting its named volume:

```bash
docker compose rm -sf db
docker compose up -d db
docker compose up -d web
curl http://localhost:5000/records
```

The record remains because `db_data` survives container recreation.

Inspect the volumes:

```bash
docker volume ls
docker volume inspect day11-stack_db_data
docker volume inspect day11-stack_queue_data
```

`queue_data` preserves RabbitMQ node data. A volume alone does **not** guarantee
that every message survives. Queues must be durable, messages must be published
as persistent, and consumers must acknowledge them correctly. `/queue-check`
declares `test_queue` as durable but does not publish a message.

## 8. Stop, recreate, and delete

Stop and remove containers/networks while keeping named volumes:

```bash
docker compose down
docker compose up -d
```

The database record should still be present after recreation.

> **Destructive:** the next command deletes `db_data` and `queue_data`,
> including the PostgreSQL records and RabbitMQ state.

```bash
docker compose down -v
```

`docker compose down` preserves named volumes. `docker compose down -v`
deletes them.

## Troubleshooting

| Symptom | Likely cause | Diagnostic command | Correct fix |
|---|---|---|---|
| Port 5000 is already allocated | Another process/container uses it | `docker ps --format 'table {{.Names}}\t{{.Ports}}'` | Stop that process or change the host side of `5000:5000` |
| Web cannot connect just after startup | Dependency is still initializing | `docker compose ps` | Wait for healthy status; inspect dependency logs |
| Database is unhealthy | Bad credentials, old incompatible volume, or startup error | `docker compose logs db` | Correct variables; for disposable lab data only, recreate with `down -v` |
| Redis is unhealthy | Redis did not start or cannot answer PING | `docker compose logs cache` | Fix the reported startup/configuration error |
| RabbitMQ startup is slow | First boot and recovery can take time | `docker compose logs queue` | Wait for health; do not remove its health `start_period` |
| A hostname does not resolve | Typo in a service name | `docker compose config --services` | Use exactly `db`, `cache`, or `queue` |
| Service cannot reach another service | Wrong network attachment | `docker network inspect day11-stack_backend` | Attach both communicating services to `backend` |
| Persistent data is unexpectedly missing | Wrong/new volume or project name | `docker volume ls` | Use the same project name and inspect the mounted volume |
| Data vanished after shutdown | `docker compose down -v` was used | `docker volume ls` | Restore from backup; deleted lab volumes are otherwise unrecoverable |
| Docker commands cannot connect | Docker Desktop/Engine is not running | `docker info` | Start Docker Desktop or the Docker daemon |
| `docker-compose` is missing | Legacy Compose v1 is not installed | `docker compose version` | Use modern `docker compose` |
| RabbitMQ rejects `guest` | Guest access policy or credentials changed | `docker compose logs queue` | Use this lab's unchanged official-image configuration, or create a dedicated user for non-lab environments |
| `ping` or `curl` is missing in web | Slim images omit OS utilities | `docker compose exec web python --version` | Use the documented Python DNS checks; do not bloat the image just for ping |
| Memory inspection returns `0` | Wrong container inspected or limit omitted | `docker compose config` | Inspect `docker compose ps -q web`; confirm `mem_limit: 256m` |
| A container repeatedly restarts | Its main process is genuinely failing | `docker compose ps && docker compose logs <service>` | Fix the reported application/configuration error; restart policy is not a fix |

## Security and production notes

- Backend ports `5432`, `6379`, `5672`, and `15672` are not published.
- No service is privileged, uses host networking, or mounts host directories.
- The web process runs as an unprivileged `appuser`.
- Flask debug mode is disabled.
- The Flask development server is acceptable for this lab, but production
  deployments should use a WSGI server such as Gunicorn.
- Production systems should use unique secret credentials, authenticated Redis,
  a dedicated RabbitMQ user, encrypted connections, backups, and tighter image
  version/digest policies.

## Day 10 compared with Day 11

| Day 10 | Day 11 |
|---|---|
| Small number of services | Four-service stack |
| Basic Compose structure | Application, database, cache, and queue |
| Shared volume | Purpose-specific named-volume persistence |
| Simple container communication | Service discovery across two networks |
| Basic networking | Health checks, restart policies, memory controls, private backend ports |

## Instructor discussion

Ask students:

1. Why does `localhost` inside web not refer to PostgreSQL?
   - Expected: every container has its own network namespace; use service DNS.
2. Why use both an unpublished port and a separate frontend network?
   - Expected: they control host access and container-to-container access
     independently.
3. Why is Redis not persisted in this lab?
   - Expected: it represents disposable cache data that can be rebuilt.
4. Does `queue_data` make every RabbitMQ message durable?
   - Expected: no; durable queues, persistent messages, and acknowledgements
     are also required.
5. Why retain retries after adding health checks?
   - Expected: dependencies can fail or restart at any point after startup.
6. What observation proves the memory limit is active?
   - Expected: Docker reports `268435456` in `HostConfig.Memory`.
