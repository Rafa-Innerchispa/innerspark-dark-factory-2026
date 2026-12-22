# Exposure Stage 3

Build and run:

```sh
docker build -t exposure-stage3 ./stage-3
docker run --rm -e PORT=8000 -p 8000:8000 exposure-stage3
```

The service stores state in `/data/state.json` and binds the supplied `PORT` on all
interfaces. `GET /health` is the readiness check.
