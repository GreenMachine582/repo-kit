# Changelog

## [0.10.0](https://github.com/GreenMachine582/repo-kit/compare/v0.9.1...v0.10.0) (2026-12-28)


### Features

* **memory:** index notes over budget instead of leaving them out ([06f648b](https://github.com/GreenMachine582/repo-kit/commit/06f648b8b18d303cae39e48b829b75666f9b21e8))
* **memory:** limit a global note to a family of repos with repos: ([9a58d55](https://github.com/GreenMachine582/repo-kit/commit/9a58d556089d0b20952f8eb43c06840523459a7a))
* **memory:** load the same memory layers into every Claude session ([9972d06](https://github.com/GreenMachine582/repo-kit/commit/9972d06cf544cd283182fe6d4abd9838884a67b5))


### Bug Fixes

* **memory:** keep the hook's text UTF-8 on Windows, and one bad note from blanking it ([0ff65ae](https://github.com/GreenMachine582/repo-kit/commit/0ff65ae04d29119250264fa73a2605587f2056c0))
* **wt:** say how to finish a branch checked out in the main checkout ([ba723c1](https://github.com/GreenMachine582/repo-kit/commit/ba723c1b4ae87f103dab6f1acb0cf5926e1bea1e))

## [0.9.1](https://github.com/GreenMachine582/repo-kit/compare/v0.9.0...v0.9.1) (2026-12-20)


### Bug Fixes

* **cli:** replace unencodable characters in console output ([534464a](https://github.com/GreenMachine582/repo-kit/commit/534464a9b8da8afc4adab1e3e43477b27fa2e6bb))
* **doctor:** ask origin whether the base branch exists ([abd0fd6](https://github.com/GreenMachine582/repo-kit/commit/abd0fd6e6bf6bc65f209680530637533d392ba15))
* **settings:** keep merged branches in dev-main, delete them from wt done ([1e1d662](https://github.com/GreenMachine582/repo-kit/commit/1e1d6620894445dc5a2f93586eb6ba6154d9b899))
* **tasks:** prune warnings wait for every task that depends on the one they name ([1d85194](https://github.com/GreenMachine582/repo-kit/commit/1d85194fe1834945b9dcb9dc2215c51d31bb5104))
* **wt:** finish a branch whose head is already in its base, even with a PR ([af16868](https://github.com/GreenMachine582/repo-kit/commit/af1686885f559c88399e94326ec2e136fa73e2f4))

## [0.9.0](https://github.com/GreenMachine582/repo-kit/compare/v0.8.0...v0.9.0) (2026-12-19)


### Features

* **commit:** add rk commit, which commits a message given as data ([8377f3e](https://github.com/GreenMachine582/repo-kit/commit/8377f3e9fe275019dc7f10705e54ce13e338178b))
* **profiles:** add the live profile, for repos whose main is what runs ([1e79f1f](https://github.com/GreenMachine582/repo-kit/commit/1e79f1f149d4c220fa60e7254716891ed6da66c3))
* **profiles:** add the main-only profile, with opt-in releases and stale ruleset deletion ([6c2bee3](https://github.com/GreenMachine582/repo-kit/commit/6c2bee3128faa9885429461e00d0c6bb53b6de66))


### Bug Fixes

* **config:** reject an unknown project.release_type ([4fa9a1d](https://github.com/GreenMachine582/repo-kit/commit/4fa9a1d92fa6a0327cbcd4b23a06668dd93e3417))

## [0.8.0](https://github.com/GreenMachine582/repo-kit/compare/v0.7.0...v0.8.0) (2026-12-18)


### Features

* **tasks:** add rk tasks check --merged and name merged dependencies in wt start --task ([e80abc8](https://github.com/GreenMachine582/repo-kit/commit/e80abc884edff14d680deb40eda1b49c4384cd4f))
* **templates:** seed a REVIEW.md with review rules in every repo ([0f6018e](https://github.com/GreenMachine582/repo-kit/commit/0f6018eb6050e50bf5f9da219f94534940583370))
* **upgrade:** rk upgrade installs the release's rk itself, and a lock is never trimmed ([50b3122](https://github.com/GreenMachine582/repo-kit/commit/50b31228f0b25d0412b839f9427883ebd5d0268f))
* **wt:** add rk wt publish, which publishes commits through the Git Data API ([db95940](https://github.com/GreenMachine582/repo-kit/commit/db959408daca2a5036b9d456b72ac5b3fbaf5891))


### Bug Fixes

* **sync:** refuse an unknown lock layer only from an older rk ([8d4bbbb](https://github.com/GreenMachine582/repo-kit/commit/8d4bbbb4f3b586553e5abec228872ff48715ae61))
* **upgrade:** keep the extras/tasks layer and record no commit for unmanaged callers ([5f08e28](https://github.com/GreenMachine582/repo-kit/commit/5f08e2866088024badbdc5aa00200a7e2a8d7220))
* **wt:** let wt done finish a branch with nothing beyond a local base ([7e0b572](https://github.com/GreenMachine582/repo-kit/commit/7e0b5720d5d737a86b44e5bd2edeb7bb6c61d302))
* **wt:** send a deleted file's old mode to the Git Data API ([16bad2b](https://github.com/GreenMachine582/repo-kit/commit/16bad2b6316c3dd780ba3706e82a7b36e057e0d1))

## [0.7.0](https://github.com/GreenMachine582/repo-kit/compare/v0.6.0...v0.7.0) (2026-12-05)


### ⚠ BREAKING CHANGES

* **json:** `rk doctor --json` and `rk status --json` no longer print their schema_version 1 documents. They print the rk/1 envelope: the checks and status data are under `result`, and `error` is now `errors[]`. See docs/api.md.

### Features

* **doctor:** warn when the repo-kit plugin is enabled but not installed ([61dc3bd](https://github.com/GreenMachine582/repo-kit/commit/61dc3bdab447ce70c2db13f97cb6e14f96f5ae21))
* **install:** seed tasks.toml and the TODO.md tasks block ([dd5be45](https://github.com/GreenMachine582/repo-kit/commit/dd5be45bb59fdd24d156101227445e48cdeaf84c))
* **json:** --json on doctor, status, sync --check, github diff, branches prune and check * ([37af59e](https://github.com/GreenMachine582/repo-kit/commit/37af59e592f8829f95a25d6e7ef7d3bf306b3dc1))
* **json:** --json on fleet doctor, fleet sync --check and fleet upgrade ([565e88a](https://github.com/GreenMachine582/repo-kit/commit/565e88a5fd66215264a633dd9445c66153cc222a))
* **json:** move doctor --json and status --json onto the rk/1 envelope ([6fecd32](https://github.com/GreenMachine582/repo-kit/commit/6fecd32d7447b6f8b29834568aa75d1ad93b7264))
* **new:** rk new creates a repo from a starter and bootstraps it ([d156cc8](https://github.com/GreenMachine582/repo-kit/commit/d156cc85090d30e372195fbc1221c7104e7449fd))
* **plugin:** next-task and open-pr skills, with a [plugin] table ([9fccb15](https://github.com/GreenMachine582/repo-kit/commit/9fccb15c1dafde9181577b13784bf0a404462d4c))


### Bug Fixes

* **doctor:** import json again after merging dev ([e92772d](https://github.com/GreenMachine582/repo-kit/commit/e92772dff4f09716fe1164ddd1ed37649566d1a5))
* **rulesets:** require pr-checks / zizmor only from repo-kit 0.7.0 ([ed0d1cb](https://github.com/GreenMachine582/repo-kit/commit/ed0d1cbd6357eb91631158292fd869287cbb082d))

## [0.6.0](https://github.com/GreenMachine582/repo-kit/compare/v0.5.0...v0.6.0) (2026-12-04)


### Features

* **checks:** a pre-commit hook refuses a task file out of sync ([06fbbe7](https://github.com/GreenMachine582/repo-kit/commit/06fbbe760d98fe19801c99101021e233f586a307))
* **starters:** repo starters and their renderer, moved from mission-control ([6082fad](https://github.com/GreenMachine582/repo-kit/commit/6082fade42a2acb270eb7b79fe4fbb707b0fd563))
* **tasks:** derive staleness from git, and one task lifecycle ([7c322d0](https://github.com/GreenMachine582/repo-kit/commit/7c322d06985b839691b522565df8dd9b29501b1a))
* **tasks:** warn release_due when enough has merged since the tag ([1b6cefa](https://github.com/GreenMachine582/repo-kit/commit/1b6cefaa11630f184df27557294b1c7d6dd8b8b8))


### Bug Fixes

* **checks:** exempt Dependabot PRs from the pr-title rule ([59a5f46](https://github.com/GreenMachine582/repo-kit/commit/59a5f46eb60e7eaa312b30555585b7c4fec1dcaa))
* **github:** show GitHub's error body when a gh call fails ([87568f7](https://github.com/GreenMachine582/repo-kit/commit/87568f7b02668f27b426948611b55c9f3d3b68cd))

## [0.5.0](https://github.com/GreenMachine582/repo-kit/compare/v0.4.0...v0.5.0) (2026-12-01)


### Features

* add `wt start --if-missing` and warn when setup dirties the tree ([fe7da6d](https://github.com/GreenMachine582/repo-kit/commit/fe7da6dd12e56b449363de27a924a86e5f64f55c))
* add tasks.toml and rk tasks check, list, show and next ([5bc1013](https://github.com/GreenMachine582/repo-kit/commit/5bc10133515710b6dd5c3119af0b6a021cab10a1))
* add the rk/1 JSON envelope, error codes and exit codes ([eb483be](https://github.com/GreenMachine582/repo-kit/commit/eb483befb9bd83e8efccaf555b0cd82017efc154))
* add unattended mode (RK_UNATTENDED / --unattended) ([acca864](https://github.com/GreenMachine582/repo-kit/commit/acca864857dfa8646e1ff34b02edc4e4029aa96b))
* container parity (container CI job, path checks, containers.md) ([dfc30f4](https://github.com/GreenMachine582/repo-kit/commit/dfc30f49df8762a751978ca7ac319b62485a8b95))
* serialise rk's writes to a repo with a per-repo lock ([6dda1e7](https://github.com/GreenMachine582/repo-kit/commit/6dda1e75b32c39e27d412171401b15ed6aa8b98f))
* tasks render, the pr-checks tasks job and wt start --task ([5e74c2d](https://github.com/GreenMachine582/repo-kit/commit/5e74c2d43ff334c3348f7ce9a4ce7f8e3f5b7527))


### Bug Fixes

* pin the callers by commit on a plain sync ([e25175d](https://github.com/GreenMachine582/repo-kit/commit/e25175df229022239316ead52404577cc15b6ed5))
* point doctor's ref-pin hint at sync and check the SSH key file ([d304db9](https://github.com/GreenMachine582/repo-kit/commit/d304db91d3fede975ad9130c2a226113bff4ad5d))
* refuse when this rk is older than the repo's pin ([f4637d4](https://github.com/GreenMachine582/repo-kit/commit/f4637d413c47388438af719a571d12e444d1d09c))
* show the pin move in the upgrade file table ([f371470](https://github.com/GreenMachine582/repo-kit/commit/f371470b52b9e3c9c67eedbb699bfac7faf4a0b8))

## [0.4.0](https://github.com/GreenMachine582/repo-kit/compare/v0.3.0...v0.4.0) (2026-11-17)


### Features

* pin generated callers by commit as well as tag ([87a4c18](https://github.com/GreenMachine582/repo-kit/commit/87a4c182fb84efb657293f312bf7aa02a26de03f))
* require signed commits on dev and main ([7d383a9](https://github.com/GreenMachine582/repo-kit/commit/7d383a924877e9f3d03540430e98d74a25530cf9))


### Bug Fixes

* let wt done remove a branch with no commits, and point wt sync at setup ([ede99fd](https://github.com/GreenMachine582/repo-kit/commit/ede99fdba78ff9a238856a4b35cc8f4209863ca1))
* refuse rk github in a checkout without .repo-kit.toml ([4410069](https://github.com/GreenMachine582/repo-kit/commit/441006975aef53964b7d76fc57a10a33f39ab29c))

## [0.3.0](https://github.com/GreenMachine582/repo-kit/compare/v0.2.0...v0.3.0) (2026-11-17)


### Features

* add [project].extra_files for release-please extra-files ([8835c66](https://github.com/GreenMachine582/repo-kit/commit/8835c66a30794af20a170c6f447066307fb3db0b))
* add rk fleet for doctor, sync --check, configure and upgrade ([f18b82e](https://github.com/GreenMachine582/repo-kit/commit/f18b82e6ec0f83d0040b288c5970ec42135a7af3))
* add rk secrets rotate ([a737cb2](https://github.com/GreenMachine582/repo-kit/commit/a737cb26bcda1d25bc238cb6059302aecd8e3ecc))
* apply removed and renamed templates in rk sync and upgrade ([64dd778](https://github.com/GreenMachine582/repo-kit/commit/64dd778c03b1ec01bfc18bb8ed8857c905bc5d25))
* **doctor:** add --json output ([2bd315b](https://github.com/GreenMachine582/repo-kit/commit/2bd315b32744c745922ee7dda804b38a178e612f))
* **doctor:** add schema_version, stable check ids and error JSON ([17ffda3](https://github.com/GreenMachine582/repo-kit/commit/17ffda31fed06685d975b567a499e7ea4fd3582c))
* **doctor:** warn when a stored App key is old ([6177349](https://github.com/GreenMachine582/repo-kit/commit/6177349765947bb2164e0af93c26abdf821a9cc8))
* list and remove secrets recipients, and validate the App's .pem ([942c6d3](https://github.com/GreenMachine582/repo-kit/commit/942c6d36edaafa3b4fb6bd62a5762fa350c3f8eb))


### Bug Fixes

* compare the recorded mode as well as the hash in the lock ([6e85768](https://github.com/GreenMachine582/repo-kit/commit/6e8576890e9f75ba62caacb4ef5a098cbcb0d8d5))
* name the file and the way out when a removed template's file was edited ([c876f4a](https://github.com/GreenMachine582/repo-kit/commit/c876f4a6262d7c7868b9bf72740af6e8a41e5dda))

## [0.2.0](https://github.com/GreenMachine582/repo-kit/compare/v0.1.0...v0.2.0) (2026-11-17)


### ⚠ BREAKING CHANGES

* rk needs Python 3.12 or newer.

### Features

* add rk wt list to show each worktree's PR and unsaved work ([dcbd6d8](https://github.com/GreenMachine582/repo-kit/commit/dcbd6d8ca1250a8d214b228ab676f8f8988aecbc))
* record App key fingerprints and warn about conflict copies ([6e69494](https://github.com/GreenMachine582/repo-kit/commit/6e69494321fbc604f63aa5506b9edccc5c33d654))


### Bug Fixes

* keep the App keys in branch-locked environments ([12e2649](https://github.com/GreenMachine582/repo-kit/commit/12e264957443113bdcf8b0c4427ab367efef7993))
* reconcile PRs by number, clear resolved conflicts, respect deleted seeded files ([0202314](https://github.com/GreenMachine582/repo-kit/commit/0202314fe46e6cb798b104081e58e19b981e79bb))
* spell out the [pr_bot] migration and how to install sops and age ([fdfddc4](https://github.com/GreenMachine582/repo-kit/commit/fdfddc4a0d28c289617b7444632a318b833ce700))
* **worktree:** stop wt done and wt sync losing or resurrecting work ([49da404](https://github.com/GreenMachine582/repo-kit/commit/49da404b308c1e330628e16aae29f287144a0404))


### Build

* require Python 3.12 ([9190e73](https://github.com/GreenMachine582/repo-kit/commit/9190e73f742290151fb19cfd519d615391a78460))

## 0.1.0 (2026-11-16)


### ⚠ BREAKING CHANGES

* the user config's `[pr_bot]` table is gone; a leftover one is an error that names the `rk secrets` migration.

### Features

* add git and GitHub wrappers with a fake PR store ([1174e58](https://github.com/GreenMachine582/repo-kit/commit/1174e584224fe9e10521a47c0fe01a2a51fcb900))
* add rk branches prune ([b1ba64a](https://github.com/GreenMachine582/repo-kit/commit/b1ba64acd18cc71cfdbf224d74b97484b49bf80d))
* add rk configure to create the labels and store the PR bot credentials ([3ceb89f](https://github.com/GreenMachine582/repo-kit/commit/3ceb89f9ad5c9cbb76a4e5f92a329bed98815837))
* add rk doctor and run it at the end of rk bootstrap ([2a60ddc](https://github.com/GreenMachine582/repo-kit/commit/2a60ddc33a1c7e4a02d72ee14252f22272802bcf))
* add rk github apply ([f8a6038](https://github.com/GreenMachine582/repo-kit/commit/f8a60388a0492787b801f32276747a79390e803b))
* add rk github diff for rulesets ([04a9e54](https://github.com/GreenMachine582/repo-kit/commit/04a9e54c1bae2d48277c1c432d347ea36c26f75f))
* add rk install and rk bootstrap to adopt a repo ([37bad9a](https://github.com/GreenMachine582/repo-kit/commit/37bad9ad8b36ed492f34f16087caffbd096301b3))
* add rk sync and the shared-files engine ([6ea7525](https://github.com/GreenMachine582/repo-kit/commit/6ea752560ae2ac381babcf2b85eb6f1711ccbffc))
* add rk update-prs to keep open PRs current with their base ([6dfc22c](https://github.com/GreenMachine582/repo-kit/commit/6dfc22cdfc096305b7e8bcece07371f1dbb9f241))
* add rk upgrade for templates added in a release ([740a21d](https://github.com/GreenMachine582/repo-kit/commit/740a21d5ed20ceb4e2a556c01888022f89062832))
* add rk wt start, sync and done ([41cb5a3](https://github.com/GreenMachine582/repo-kit/commit/41cb5a39b7f945d20f705a133f691b833697b729))
* add the commit and PR title rules ([b35a448](https://github.com/GreenMachine582/repo-kit/commit/b35a448d4bdc8c02e650f1b87ff68df902f2fc14))
* add the CONTRIBUTING blocks to the dev-main profile ([7010882](https://github.com/GreenMachine582/repo-kit/commit/70108821057b18b29f60021ddeaf9b61954e79a3))
* add the PR listing, status, update and comment calls for update-prs ([7b52a8f](https://github.com/GreenMachine582/repo-kit/commit/7b52a8f8ac3aa18b8f781e79fb7091d7f10deb1a))
* add the pr-checks caller to every repo ([ee5bbed](https://github.com/GreenMachine582/repo-kit/commit/ee5bbed9005e4aa3cdcc8993260100ea2d91be00))
* add the release caller to dev-main repos ([d8b3c66](https://github.com/GreenMachine582/repo-kit/commit/d8b3c669b2c7752ebf4575b6fd936a9d8c9a4c82))
* build and diff the repo settings ([177eed0](https://github.com/GreenMachine582/repo-kit/commit/177eed09e0b94cf3a0d83d943ab7ad3272c182a6))
* build the dev-main rulesets in code and diff them ([c134e12](https://github.com/GreenMachine582/repo-kit/commit/c134e12940c60bc7d4d96a19e84b38b43a4d5407))
* enrol only the Apps a repo uses ([b76e052](https://github.com/GreenMachine582/repo-kit/commit/b76e05250587b7ca7d7d3e2b2cb4a5315d15039a))
* install the commit-msg hook with rk install --hooks ([c78119c](https://github.com/GreenMachine582/repo-kit/commit/c78119ceae640b9123123c03b4e80041c7c60695))
* keep the Apps' credentials in a sops + age file and enrol both bots ([6f032a6](https://github.com/GreenMachine582/repo-kit/commit/6f032a61be49022f77afd1a5ea4ca6253686341b))
* let a file hold several blocks, and tighten what rk sync refuses ([99d6d4a](https://github.com/GreenMachine582/repo-kit/commit/99d6d4a604b2684e11a54b2be82b079fc4516f75))
* let rk secrets init write the user config entry itself ([dc22f89](https://github.com/GreenMachine582/repo-kit/commit/dc22f893f4966413521d2db2ac22596427661dfd))
* list every PR for a branch ([6a792eb](https://github.com/GreenMachine582/repo-kit/commit/6a792ebd66b24895b5c9af4084c65ac6b267bfdb))
* load .repo-kit.toml and the user config, rejecting unknown keys ([706fc1c](https://github.com/GreenMachine582/repo-kit/commit/706fc1cd37443b60d74b258252351c3933246ac2))
* manage immutable releases with rk github ([e174f1d](https://github.com/GreenMachine582/repo-kit/commit/e174f1d680c91ebefecf9cae819a96820319d74f))
* manage release-please-config.json in dev-main repos ([6124de8](https://github.com/GreenMachine582/repo-kit/commit/6124de8ca3bd66940753758516f85e44bd801df0))
* offer the project's version to seeded templates ([f9aa140](https://github.com/GreenMachine582/repo-kit/commit/f9aa140d1c9baabca60394cf502a5648c36535b8))
* report ruleset drift in rk doctor ([5fac589](https://github.com/GreenMachine582/repo-kit/commit/5fac5892aa0b50db59abc70d14009d2e77b40151))
* report settings drift in rk doctor ([7862ea8](https://github.com/GreenMachine582/repo-kit/commit/7862ea858cabba16263d1686021efd19eca4b7e8))
* show overrides on reusable workflows as OK in doctor ([9e9fc8a](https://github.com/GreenMachine582/repo-kit/commit/9e9fc8a61c268b452d134538385f663f6c9b4829))


### Bug Fixes

* exit 1 from rk secrets init until this machine can decrypt ([3899e15](https://github.com/GreenMachine582/repo-kit/commit/3899e15f89f92f2311d9da8b8ec8e57387d79eb7))
* give the [pr_bot] migration steps in an order that works ([92d9973](https://github.com/GreenMachine582/repo-kit/commit/92d99730762b4ee506922a424db10d94e7ea549c))
* harden rk upgrade's pin handling and messages ([7a56e31](https://github.com/GreenMachine582/repo-kit/commit/7a56e31b2dbe82c8c8ad3d9dd3e653f6430765ba))
* make rk secrets init's next step clear and suggest a path from ~ ([90b30b0](https://github.com/GreenMachine582/repo-kit/commit/90b30b0747d8b9a2ee94231a5a5cf46bc9fe9cf3))
* run rk with -P in the reusable workflows so a PR can't shadow it ([72c373d](https://github.com/GreenMachine582/repo-kit/commit/72c373df62d183e4cbfedfe7b5fb3f2542e9e1be))
* say that the plugin skills need rk on PATH ([9026374](https://github.com/GreenMachine582/repo-kit/commit/90263741145125492b3c82138f9654fdcc250537))


### Build

* add strict mypy and ruff's bugbear, simplify, pathlib and bandit rules ([563453b](https://github.com/GreenMachine582/repo-kit/commit/563453b1d6a836f9a8c221c3584114dee626b6c3))

## Changelog
