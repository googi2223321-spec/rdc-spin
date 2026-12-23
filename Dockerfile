# Rust 1.89+ is required by transitive dependencies using Rust edition 2024.
FROM rust:1.89-bookworm AS builder
WORKDIR /app

# Copy manifests and sources first for better Docker layer caching.
COPY Cargo.toml ./
COPY rust ./rust
COPY templates ./templates

# The supplied lockfile was stale (it did not describe this package). Generate a
# fresh lockfile from this manifest, then use it consistently for this build.
RUN cargo generate-lockfile \
    && cargo build --release --locked

FROM debian:bookworm-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=builder /app/target/release/radmail-spin /usr/local/bin/radmail-spin
COPY static ./static
COPY templates ./templates
EXPOSE 8000
CMD ["radmail-spin"]
