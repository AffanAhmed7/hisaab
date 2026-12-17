# ADR 0006: Images on S3-compatible storage via obstore

- Status: Accepted
- Date: 2026-12-17

## Context
After ADR 0005, audit state and events were shared between API instances, but images (the
normalised upload and the OpenCV output) were still files on each instance's disk. An audit
uploaded to one instance couldn't be preprocessed or OCR'd by another, and the TTL sweep on one
instance couldn't delete another's images: a retention promise ("we don't keep your bill") that
only held per machine.

## Decision
- `S3BlobStore` implements the existing `BlobStore` protocol (`put / get / delete_prefix`) on any
  S3-compatible service: AWS S3, Cloudflare R2 (no egress fees, reachable from Pakistan) or MinIO.
  It is enabled by `HISAAB_BLOB_URL=s3://bucket[/prefix]`, with `HISAAB_S3_ENDPOINT_URL` /
  `HISAAB_S3_REGION` for non-AWS providers.
- **Client: obstore** (async Python bindings to Rust's `object_store`, the library Apache Arrow
  and Delta Lake use), rather than aiobotocore or boto3 in threads:
  - It is async-native, with no thread pool around a blocking SDK.
  - It has no `botocore` dependency. aiobotocore pins exact botocore versions, which regularly
    conflicts with other packages.
  - It brings retries, timeouts and multipart uploads built in, and one small wheel per platform.
- **Credentials** come only from the standard AWS environment or an instance/task role, never from
  `HISAAB_*` settings, so they follow the platform's secret management.
- **Same key rules everywhere:** the key validator shared with the local store rejects traversal and
  absolute keys. `delete_prefix` matches whole path segments (`a1/` never deletes `a10/`) and
  deletes in batches of 1000, the DeleteObjects limit.
- **Readiness:** a one-item LIST proves the endpoint, bucket and credentials. It is added to
  `/ready` as `blobs`.
- **Tests run everywhere:** moto's S3 server runs in-process, so the blob contract suite (memory,
  local, S3) and the two-instance flow use real S3 calls with no Docker and no skipping.

## Consequences
- All three shared stores (Postgres, Redis, S3) are now in place: any instance can take any step
  of any audit, and any instance's sweep deletes the audit's images.
- As a backstop to the sweeper, production buckets should have a lifecycle rule expiring objects
  after a day or two, so images are deleted even if the app is down.
- Compose keeps a local volume by default: there is no freely redistributable S3 server image to
  bundle, and moto is a test double, not a dev dependency for running the stack.
