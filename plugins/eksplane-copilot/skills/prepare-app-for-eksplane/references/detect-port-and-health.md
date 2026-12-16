# Find the listening port and the health route

The values file must state what the process does, so read the code. Evidence ranks in this order; a higher rank overrides a lower one.

1. The address the server binds in source or framework configuration.
2. The command the container runs (`CMD`, `ENTRYPOINT`, a start script): `--port`, `-p`, `--bind`, `-b`.
3. `ENV` lines in the Dockerfile that the code reads (`PORT`, `SERVER_PORT`, `ASPNETCORE_URLS`).
4. `EXPOSE` in the Dockerfile. It documents intent and binds nothing; use it only to confirm.
5. The framework default, when nothing above sets a port.

## Where to look, by stack

Search with the editor's search tool or `git grep -nE '<pattern>'`. Ignore test, example and vendored directories.

| Stack | Port: search for | Default when unset | Binds loopback by default | Health route: search for |
|---|---|---|---|---|
| Node.js (Express, Fastify, Koa, NestJS, `http`) | `\.listen\(` and the variable passed to it; `process\.env\.PORT` | none; the code decides | Fastify: yes (`host` must be `0.0.0.0`). Express and `http`: no | `\.(get|route)\(\s*['"]/(health|healthz|ready|readyz|live|livez|ping|status)` |
| Next.js | `next start` in `package.json` scripts, `-p`, `PORT` | 3000 | no | a route file under `app/api/` or `pages/api/` named for health |
| Python, gunicorn | `--bind`, `-b`, `bind =` in `gunicorn.conf.py` | 8000 | yes (`127.0.0.1:8000`) | route decorators: `@app\.(get|route)\(\s*['"]/(health|healthz|ready|live)` |
| Python, uvicorn or hypercorn | `--host`, `--port`, `uvicorn\.run\(` | 8000 | yes | same as above |
| Python, Flask or Django development server | `app\.run\(`, `runserver` | 5000, 8000 | yes | Not a production server; ask before containerizing it as is |
| Java, Spring Boot | `server\.port` in `application*.properties` or `application*.yml`; `SERVER_PORT` | 8080 | no | `/actuator/health`, only if `spring-boot-starter-actuator` is a dependency; `management\.server\.port` moves it to another port |
| Go | `ListenAndServe\(`, `Addr:`, `os\.Getenv\("PORT"\)` | none | only if the address is written as `127.0.0.1:` or `localhost:` | `HandleFunc\(\s*"/(health|healthz|ready|live)` and router equivalents |
| .NET (ASP.NET Core) | `ASPNETCORE_URLS`, `ASPNETCORE_HTTP_PORTS`, `UseUrls\(`, `Kestrel` in `appsettings*.json` | 8080 in .NET 8 and later container images, 80 before | no | `MapHealthChecks\(` |
| Ruby (Rails, Puma) | `port` in `config/puma.rb`, `-p` in the start command | 3000 | no | `/up` in `config/routes.rb` (Rails 7.1 and later), or a health route |
| nginx, static sites | `listen` in the nginx configuration copied into the image | 80 | no | usually none; use `tcpSocket`, or `/` if the index must load |

A server that binds loopback inside a container accepts no connection from the kubelet or the Service. Fix the bind address (`--bind 0.0.0.0:8000`, `--host 0.0.0.0`, `host: '0.0.0.0'`) in the start command or configuration, not in the values file.

## When the port comes from an environment variable

If the code reads `PORT` (or similar) with a fallback, the container port is whatever the variable is in the cluster. Pin it: choose the fallback value, set that variable under `env` in `deploy.values.yaml`, and use the same number for `containerPort`. Then the chart, the Service and the process agree whatever the base image sets.

## Choosing the probes

- A route that answers 2xx without credentials and without calling a paid or rate-limited dependency: use it as `readinessProbe.httpGet.path`.
- Separate readiness and liveness routes (`/ready` and `/live`, `/readyz` and `/livez`): readiness route for `readinessProbe`, liveness route for `livenessProbe`. Never point `livenessProbe` at a route that checks a database; an outage of the database would restart every pod.
- A route that returns 401 or 403 without a token is not usable as a probe.
- No route: use `tcpSocket` on port `http`, as Eksplane's own example values do, and tell the developer that this proves only that the port accepts connections. Offer to add a route; add it only if they agree, in their framework's idiom.
- Slow start (JVM, large model load): add `startupProbe` with the same check and a `failureThreshold * periodSeconds` that covers the measured start time, instead of raising `initialDelaySeconds` on readiness.

## Ambiguous: stop and ask

Ask the developer, quoting the evidence, when:

- two or more ports are bound (application and metrics, HTTP and gRPC, admin). The workload chart exposes one. Ask which one takes user traffic; if more than one must be reachable, the own-chart path applies;
- the Dockerfile and the code disagree (for example `EXPOSE 3000` and `listen(8080)`);
- the port is computed, read from a file that is not in the repository, or set only by an orchestrator;
- the repository builds several services from one Dockerfile or has several Dockerfiles. One release deploys one image; ask which service this is;
- the only health route requires authentication.

Write nothing until the answer is in.
