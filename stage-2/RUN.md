# Exposure Stage 2

Build and run:

```sh
docker build -t exposure-stage2 ./stage-2
docker run --rm -e PORT=8000 -p 8000:8000 exposure-stage2
```

The service stores state in `/data/state.json` and binds the supplied `PORT` on all
interfaces. `GET /health` is the readiness check.
