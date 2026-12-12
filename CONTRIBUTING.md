# Contributing

Contributions and clear bug reports are welcome. For a substantial change, open an issue first so the intended behavior can be discussed before implementation.

## Development setup

The supported local setup uses Docker Compose:

```sh
docker compose up --build
```

The service listens on `http://localhost:8080`; API documentation is available at `/docs`. The Compose setup requires Docker with the Compose plugin. For local Python development, install the packages from `requirements.txt` and make sure FFmpeg and a supported JavaScript runtime are available.

```sh
python -m pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Pull requests

- Keep changes focused and describe the behavior they add or fix.
- Update the README or API documentation when request, response, status, callback, or configuration behavior changes.
- Include steps to reproduce a fix or manually verify a feature. For API changes, include representative requests and responses.
- Do not commit downloaded media, secrets, credentials, or persistent job data.
- Confirm the Docker image builds with `docker compose build` before opening a pull request.

GitHub Actions builds the image for pushes and pull requests targeting `main`. Publishing is reserved for stable SemVer releases; see the container publishing section in the README.

## Licensing

This project is licensed under AGPL-3.0. Contributions should be submitted with permission to distribute them under that license.
