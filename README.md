# actions

My GitHub Actions sandbox. Actions start here and graduate to their own
repositories when their interfaces settle.

## Cloudflare Workers

Run these steps after checkout, installing the project's locked `cf` CLI,
and authenticating to Cloudflare. The actions run `./node_modules/.bin/cf`
in `working-directory` and require Bash and `jq`. Install `gh` for PR comments.
Keep build steps, credentials, environments and deployment policy in the caller.

```yaml
- name: Deploy
  id: deploy
  uses: sagikazarmark/actions/cf-deploy@v0.1.0
  with:
    working-directory: demo
    message: ${{ github.sha }}
```

```yaml
- name: Preview
  id: preview
  uses: sagikazarmark/actions/cf-preview@v0.1.0
  with:
    working-directory: demo
    comment: true
```

Both actions accept `working-directory` (default `.`), `shell` (default
`bash`, e.g. `devenv shell -- bash -e {0}`), optional `mode`, `prebuilt`
(default `false`) and `summary` (default `true`). Use `prebuilt: true` for
existing `.cloudflare/output/v1` built for the same mode and deployment type.
Set `CLOUDFLARE_PREVIEW_BUILD=true` when building a preview with `cf-wrangler build`.
Both actions return `url` for `environment.url` and Markdown `summary` even
when writing to the job summary is disabled.

- [`cf-deploy`](cf-deploy/action.yaml) runs `cf deploy`. Set `tag` and
  `message` for the Worker version. The reported `url` prefers an explicit
  `url` input, then a custom domain, then a concrete HTTP(S) target.
  Also returns `version-id` and `targets` (JSON).
- [`cf-preview`](cf-preview/action.yaml) runs `cf previews deploy`.
  `preview-name` defaults to `pr-<number>` on a PR, otherwise the CLI chooses.
  `url` prefers the stable link and falls back to `deployment-url`. Also returns
  `preview-id`, `deployment-id`, `preview-urls` and `deployment-urls` (JSON arrays).
  `comment: true` updates a single comment per preview on a PR. The job needs
  `pull-requests: write`; `github-token` defaults to the job token.

For several previews in one comment, leave `comment` off and use the
[comment helper](cf-preview/comment/action.yaml) once with a stable preview ID:

```yaml
- uses: sagikazarmark/actions/cf-preview/comment@v0.1.0
  continue-on-error: true
  with:
    preview-id: ${{ steps.app.outputs.preview-id }}
    body: |
      App: ${{ steps.app.outputs.url }}
      Site: ${{ steps.site.outputs.url }}
```

## Resumable releases

The caller selects a version, serializes releases and controls permissions.
Use the same pinned revision of these actions throughout a run. They require
Python 3.11+, Git and, for GitHub operations, `gh`. The GitHub actions need
`contents: write` for mutations and do not require a checkout.

1. In a read-only job, check out the **versioned commit** and run
   [`cargo-publish`](cargo-publish/action.yaml) with `mode: verify`,
   `version: 1.2.3` and `workspace: true` for a coordinated workspace.
   Export its `record` output as a job output. This runs a locked Cargo
   publication dry run and records the SHA-256 of each staged archive.
2. [`git-tag`](git-tag/action.yaml) takes `tag: v1.2.3`, a full `target`
   commit SHA, optional `message` and a single-line `record`. It creates an
   annotated tag or verifies the existing target and supplied annotation.
   A fresh dispatch can recover `sha` and `record` with `lookup: true`;
   validate the source against your protected branch before publishing.
3. Check out the same SHA in the protected publishing job. Pass the original
   `record` to `cargo-publish` with `mode: check`. If `pending` is not `[]`,
   obtain a fresh crates.io token and call it with `mode: publish`, the
   same inputs and `token`. Already published crates must match the record
   and not be yanked. Cargo orders the remaining uploads. `published` and
   `skipped` are JSON arrays. Allow time for the sparse index to catch up.
4. [`github-release`](github-release/action.yaml) takes `tag`, `target`,
   `prerelease` and `generate-notes`. Supply `files` as newline-separated
   local paths for the **complete** asset set. Use unique, simple filenames.
   With assets it resumes a matching draft by name and GitHub SHA-256 digest.
   Without assets it creates the release directly. Conflicting or incomplete
   remote assets require investigation; nothing is overwritten or deleted.

```yaml
- id: verify
  uses: sagikazarmark/actions/cargo-publish@COMMIT_SHA
  with:
    shell: devenv shell -- bash -e {0}
    workspace: true
    version: ${{ needs.version.outputs.version }}
    mode: verify
```

Cargo publication targets crates.io only. Use `curl`, a pinned Cargo with
workspace publish support and a clean Git checkout. Package selection uses
Cargo `publish` and manifest `metadata.release.release` settings, not external
cargo-release configuration. A package without `workspace: true` must be
at `working-directory`. All selected crates must share the requested version.
Keep the verified record, toolchain and lockfiles unchanged on retries.

## Testing

```sh
actionlint
git ls-files -z '*.sh' | xargs -0 shellcheck
bash tests/test.sh
python3 -B tests/test_release.py
```

CI also runs the composite actions against a fake `cf` executable to
check their input and output wiring. Tests need no Cloudflare credentials.

## Releases

Run **Release** on `main` and choose a patch, minor or major bump.
The workflow reruns CI and publishes one `vX.Y.Z` tag for the tested commit
across all actions. Use patch for fixes, minor for new features, and major
for breaking changes. Tags are never moved. Pin consumers to the full commit
SHA with a `# vX.Y.Z` comment so Dependabot can propose updates.
