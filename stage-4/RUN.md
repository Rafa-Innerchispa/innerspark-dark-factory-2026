# Exposure Stage 4

Build and run:

```sh
docker build -t exposure-stage4 ./stage-4
docker run --rm -e PORT=8000 -p 8000:8000 exposure-stage4
```

The service stores state in `/data/state.json` and binds the supplied `PORT` on all
interfaces. `GET /health` is the readiness check.
