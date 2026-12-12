# YouTube MP3 Job Service

An asynchronous REST API that converts YouTube videos to MP3 in the background. Job state and completed MP3 bytes are kept in process memory. Temporary download and conversion files use the container's `/tmp` tmpfs and are removed after conversion.

## Run

```sh
docker compose up --build
```

The API listens on `http://localhost:8080`. Interactive OpenAPI docs are at `/docs`.

The Compose setup exposes the port on localhost. Put the service behind authentication before exposing it to a network you do not control.

## Container image publishing

GitHub Actions builds the Docker image on pushes and pull requests targeting `main`. Publishing runs only after a published GitHub release passes the image build and has a stable SemVer tag such as `v1.2.3`. The workflow pushes `ghcr.io/xilefmusics/ytd-service` with `1.2.3`, `1.2`, `1`, and `latest` tags using the repository's `GITHUB_TOKEN`.

```sh
docker pull ghcr.io/xilefmusics/ytd-service:latest
```

## API

### Create a job

```sh
curl -X POST http://localhost:8080/jobs \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://www.youtube.com/watch?v=dQw4w9WgXcQ","callback_url":"https://example.com/hooks/ytd"}'
```

Returns `202 Accepted`:

```json
{
  "job_id": "4d3e2f05-cfb5-47cb-b93a-fb9ca1eb1212",
  "status": "queued",
  "status_url": "/jobs/4d3e2f05-cfb5-47cb-b93a-fb9ca1eb1212",
  "download_url": "/jobs/4d3e2f05-cfb5-47cb-b93a-fb9ca1eb1212/download"
}
```

The callback URL is optional. When the job succeeds or fails, the service sends it a JSON `POST` containing the `job_id`, final `status`, and relative status/download URLs. A callback delivery failure does not change the job result; `callback_status` is available from the status endpoint.

### Check status

```sh
curl http://localhost:8080/jobs/4d3e2f05-cfb5-47cb-b93a-fb9ca1eb1212
```

Statuses are `queued`, `downloading`, `completed`, `failed`, `downloaded`, and `expired`. A completed MP3 can be downloaded once. The service removes its in-memory copy immediately when a download request is accepted. If it is not downloaded within five minutes of completion, it expires and is deleted.

### Download

```sh
curl -OJ http://localhost:8080/jobs/4d3e2f05-cfb5-47cb-b93a-fb9ca1eb1212/download
```

The download endpoint returns `409` while a job is queued or downloading, `410` after its MP3 was consumed or expired, and `404` when job metadata has been purged. Failed jobs return `409` with an error message.

## Configuration

| Environment variable | Default | Description |
| --- | ---: | --- |
| `AUDIO_TTL_SECONDS` | `300` | Time to retain a completed MP3 before expiry |
| `JOB_METADATA_TTL_SECONDS` | `3600` | Time to retain job metadata after it finishes |
| `DOWNLOAD_WORKERS` | `2` | Number of concurrent download workers |
| `MAX_PENDING_JOBS` | `100` | Maximum jobs waiting in the queue |
| `MAX_AUDIO_BYTES` | `268435456` | Maximum converted MP3 size (256 MiB) |
| `MAX_STORED_AUDIO_BYTES` | `1073741824` | Maximum total MP3 bytes retained in memory (1 GiB) |
| `MAX_SOURCE_BYTES` | `536870912` | Maximum downloaded source size (512 MiB) |
| `MAX_DURATION_SECONDS` | `14400` | Maximum source duration (4 hours) |
| `DOWNLOAD_TMP_DIR` | `/tmp` | Temporary conversion directory; mount a tmpfs here |

All jobs and audio disappear when the container stops or restarts. The default Compose tmpfs is 2 GiB; size it for the source files and conversion output of the number of concurrent jobs you allow.

## License

[![AGPL-3.0](https://img.shields.io/badge/License-AGPLv3-blue.svg)](LICENSE)

Copyright (C) 2026 xilefmusics. This project is distributed under the GNU Affero General Public License, version 3. See [LICENSE](LICENSE) for the full text.

Responses include an `X-Source-Code` header pointing to this repository. The service root and OpenAPI docs also identify the source repository and license for remote API users.
