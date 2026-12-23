FROM rust:1.83-bookworm AS builder
WORKDIR /app
COPY Cargo.toml ./
COPY rust ./rust
COPY templates ./templates
RUN cargo build --release

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=builder /app/target/release/radmail-spin /usr/local/bin/radmail-spin
COPY static ./static
COPY templates ./templates
ENV BIND_ADDR=0.0.0.0:8000
EXPOSE 8000
CMD ["radmail-spin"]
