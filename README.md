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

## Publish to crates.io

Run `cargo publish --dry-run --locked` (with `--workspace` when needed)
on the versioned commit before tagging. Push the commit and annotated tag
with `git push --atomic`. In the publishing job, check out the verified
commit and grant `id-token: write` for crates.io Trusted Publishing.

```yaml
- name: Authenticate to crates.io
  id: auth
  uses: rust-lang/crates-io-auth-action@3268eb413133e2960fa4ae0e963ca76380c54cd9 # v1.0.6

- name: Publish missing crates
  uses: sagikazarmark/actions/cargo-publish@COMMIT_SHA
  with:
    shell: devenv shell -- bash -e {0}
    workspace: true
    version: ${{ needs.version.outputs.version }}
    token: ${{ steps.auth.outputs.token }}
```

The action checks crates.io, calls `cargo release publish --no-verify`
for missing packages only, then waits for index visibility. Rerun failed
jobs after an interruption.
An existing non-yanked name/version counts as published; this assumes the
release workflow controls publication. A failed lookup or yank stops the job.

[`cargo-publish`](cargo-publish/action.yaml) requires Python 3, Git, curl,
Cargo and cargo-release. Use a clean checkout, the default crates.io registry
and a shared version. Selection follows Cargo `publish` and manifest release
settings. Without `workspace: true`, run in the package's `working-directory`.
Finish in a separate job with `gh release create "$TAG" --verify-tag --generate-notes`.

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
