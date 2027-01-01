# Changelog

## [5.0.0](https://github.com/get2knowio/remo/compare/v4.4.2...v5.0.0) (2027-01-01)


### ⚠ BREAKING CHANGES

* **deps:** remo now requires Python 3.13 or later on the workstation (ansible-core 2.22). uv installs are unaffected; pipx users on an older system Python must point pipx at Python 3.13+.
* **sessions:** detach is now Ctrl-] then d. Ctrl-d reaches the program in the terminal (at a shell prompt it ends the shell, and so the terminal). Live Zellij sessions end when a host switches; see docs/upgrading-to-6.md.
* **sessions:** Remo migrates managed project sessions from Zellij to tmux.
* **install:** remo-cli is no longer published to PyPI; 4.4.2 is the last PyPI version. Install and upgrade with install.sh / remo self-update.
* `remo shell -p PROJECT --exec CMD` now exits with CMD's exit status on remote hosts too (previously always 0); an ssh connection failure during `--exec` exits 255. Plain `remo shell` sessions without `--exec` are unchanged.
* **providers:** AWS support requires `remo-cli[ec2]`; the provider type and CLI group are `ec2` (`remo aws` remains as a deprecated alias).

### Features

* **ansible:** fall back to GitHub when Ansible Galaxy cannot install collections ([#420](https://github.com/get2knowio/remo/issues/420)) ([a10dc7d](https://github.com/get2knowio/remo/commit/a10dc7dea7c28b813a61cfcecdcb908ecffd9b81))
* **cli:** `remo resume` puts each terminal tab back in its own session (spec 028) ([#249](https://github.com/get2knowio/remo/issues/249)) ([a90ea9b](https://github.com/get2knowio/remo/commit/a90ea9b2dc430c74b508ed9213620ba040bd60df))
* **cli:** doctor, list, detached jobs and predictable automation output (spec 039) ([#355](https://github.com/get2knowio/remo/issues/355)) ([2609694](https://github.com/get2knowio/remo/commit/2609694bf429d079248e8b30bc92016ce949193b))
* **cli:** show the cost notice when shell, ide or resume start a stopped billable host ([#390](https://github.com/get2knowio/remo/issues/390)) ([8b8b0aa](https://github.com/get2knowio/remo/commit/8b8b0aa865f1ca29116f0fa29d8c35af9e134b9c))
* connector expose/unexpose and a project status in the tmux status row ([#400](https://github.com/get2knowio/remo/issues/400)) ([ad9cbe8](https://github.com/get2knowio/remo/commit/ad9cbe8fe827e36c4335b9d3823b726a4ea01a90))
* **deps:** move to ansible-core 2.22 and Python 3.13+ ([#403](https://github.com/get2knowio/remo/issues/403)) ([a08c6d2](https://github.com/get2knowio/remo/commit/a08c6d243c19b94c8403e2a75f42be4d8865b6a6))
* **home:** remo home, a local launcher for projects across hosts (spec 042) ([#384](https://github.com/get2knowio/remo/issues/384)) ([28470db](https://github.com/get2knowio/remo/commit/28470db0b2455395d9a97bbe8ce60840c4dbec4b))
* **ide,home:** brand the browser editor and the Home page as remo ([#432](https://github.com/get2knowio/remo/issues/432)) ([02a0fb1](https://github.com/get2knowio/remo/commit/02a0fb1c757c7cb3f8a2f60d9eb272cb04a77f2d))
* **ide:** open the project workspace file; choose the browser or print the login link ([#397](https://github.com/get2knowio/remo/issues/397)) ([3238365](https://github.com/get2knowio/remo/commit/3238365222c00c6a6bb2cb746a31a628b7094153))
* **ide:** remo ide on remote and local hosts (spec 032 slices 2-3) ([#376](https://github.com/get2knowio/remo/issues/376)) ([e4ca9a3](https://github.com/get2knowio/remo/commit/e4ca9a3e5a8a1deba6e90fdd326964fae7d8d43c))
* **ide:** the editor door, terminal-panel extension and pinned-artifact role (spec 032, slice 1) ([#339](https://github.com/get2knowio/remo/issues/339)) ([5945b8f](https://github.com/get2knowio/remo/commit/5945b8f33e4a53fd287db0cdb5a0160ee361e4cd))
* **install:** one install path for every release — GitHub Releases + install.sh --with; never PyPI (spec 031) ([#291](https://github.com/get2knowio/remo/issues/291)) ([d245472](https://github.com/get2knowio/remo/commit/d245472a3955d310121543c05dd41c58ad6b30b4))
* **local:** offer to install missing prerequisites with consent (spec 043) ([#389](https://github.com/get2knowio/remo/issues/389)) ([2d983d3](https://github.com/get2knowio/remo/commit/2d983d30a26b61f147fe61e8fb098c9d7bf642d8))
* **local:** reach a local host over SSH too — same menu, sessions and index (spec 030) ([#284](https://github.com/get2knowio/remo/issues/284)) ([62b16f0](https://github.com/get2knowio/remo/commit/62b16f0dc534f42d73478ea2b490f217a50e4f4c)), refs [#285](https://github.com/get2knowio/remo/issues/285) [#286](https://github.com/get2knowio/remo/issues/286)
* **local:** refresh stale completion scripts during remo local setup ([#424](https://github.com/get2knowio/remo/issues/424)) ([5979067](https://github.com/get2knowio/remo/commit/597906729d7b4897610f3ec4cd332270b75baa6f))
* **local:** the machine remo runs on is a Remo host — no VM, no SSH (spec 029) ([#282](https://github.com/get2knowio/remo/issues/282)) ([ec445bb](https://github.com/get2knowio/remo/commit/ec445bbcabb4e076deea06340461d891ca54a739))
* **projects:** move a project between hosts without losing uncommitted work (spec 041) ([#370](https://github.com/get2knowio/remo/issues/370)) ([19bddc3](https://github.com/get2knowio/remo/commit/19bddc3a51f2f0627545a8265e3976f0451f021e))
* **providers:** ship AWS as the remo-provider-ec2 plugin, type renamed aws -&gt; ec2 ([#258](https://github.com/get2knowio/remo/issues/258)) ([#261](https://github.com/get2knowio/remo/issues/261)) ([0267c99](https://github.com/get2knowio/remo/commit/0267c992730a84dbf13e1cf9d3cceb701265eba7))
* **providers:** ship Hetzner as the remo-provider-hetzner plugin ([#222](https://github.com/get2knowio/remo/issues/222)) ([#259](https://github.com/get2knowio/remo/issues/259)) ([ff15057](https://github.com/get2knowio/remo/commit/ff15057cb7ed74206552b307e8acec2a4ac502da))
* **sessions:** project sessions run on tmux, with several terminals and a status row (spec 033, slice 1) ([#315](https://github.com/get2knowio/remo/issues/315)) ([20257b0](https://github.com/get2knowio/remo/commit/20257b0963ad3ad8a3cced2a898d212adaed87b0))
* **sessions:** select and count project terminals (spec 033, slice 2) ([#321](https://github.com/get2knowio/remo/issues/321)) ([66515a9](https://github.com/get2knowio/remo/commit/66515a968bfd19cfd012f03a7233563036b0f99b))
* **transports:** qualify forwarding, copy and resume; label the SSM connector a preview (spec 037) ([#338](https://github.com/get2knowio/remo/issues/338)) ([1458204](https://github.com/get2knowio/remo/commit/14582047c08f6fe2b3c2c90e87de56671df0449a))
* **web:** warn that the web console is deprecated when it is used ([#431](https://github.com/get2knowio/remo/issues/431)) ([7710a49](https://github.com/get2knowio/remo/commit/7710a49cc192709ac22190a92c561554b80f0bb3))


### Bug Fixes

* **ansible:** defer a zellij upgrade while sessions are live ([#242](https://github.com/get2knowio/remo/issues/242)) ([46617a3](https://github.com/get2knowio/remo/commit/46617a368598f4efcd42efa4f73f8edaa54c338f))
* **ansible:** move off apt_repository and injected fact variables ([#408](https://github.com/get2knowio/remo/issues/408)) ([d132af2](https://github.com/get2knowio/remo/commit/d132af231bbf12f4250c41fa57de6f1aa38878f8))
* **ansible:** resolve the Hetzner resize volume name; retry plugin upgrades ([#341](https://github.com/get2knowio/remo/issues/341)) ([b6c707f](https://github.com/get2knowio/remo/commit/b6c707f94c66da63c9fc03398b1d986f95648abf))
* **ci:** cleanup actually matches AWS CI resources; reap Hetzner volumes/firewalls ([#265](https://github.com/get2knowio/remo/issues/265)) ([890e6c1](https://github.com/get2knowio/remo/commit/890e6c16cd1e9937ffce8157e6989de5462f1d78))
* **ci:** cleanup must never delete the CI's own IAM role ([#272](https://github.com/get2knowio/remo/issues/272)) ([f1e21e8](https://github.com/get2knowio/remo/commit/f1e21e8cc7fc33fab8a52539f4b67b9b666a7305))
* **ci:** never orphan a smoke-test snapshot; reap stale CI snapshots ([#262](https://github.com/get2knowio/remo/issues/262)) ([9891cb7](https://github.com/get2knowio/remo/commit/9891cb7f7c08c7a87cf1c5ae7febf361aa46c40f))
* **cp:** macOS follow-ups — refuse an unsafe rsync, full host names, exit-12 hint ([#407](https://github.com/get2knowio/remo/issues/407)) ([8e3cc75](https://github.com/get2knowio/remo/commit/8e3cc75e931461a4e7e79c885378201d96b5846d))
* **deacon:** pin deacon v0.5.0 ([#300](https://github.com/get2knowio/remo/issues/300)) ([3f14ffe](https://github.com/get2knowio/remo/commit/3f14ffed2a9551d2636746ff6106098b755363c9)), refs [#218](https://github.com/get2knowio/remo/issues/218)
* **deps:** bump vite to 8.4.4 for the dev-server RCE advisory ([#353](https://github.com/get2knowio/remo/issues/353)) ([720f11f](https://github.com/get2knowio/remo/commit/720f11f860a6bf2f6b00c633e761fe7cbae1631d))
* **ec2:** snapshot list, delete and restore skip terminated instances ([#325](https://github.com/get2knowio/remo/issues/325)) ([5023293](https://github.com/get2knowio/remo/commit/5023293cb92957a70f72ccdc3cd266cac16ff97e))
* **ide:** don't require a matching container uid on macOS ([#393](https://github.com/get2knowio/remo/issues/393)) ([663fb65](https://github.com/get2knowio/remo/commit/663fb65e4e0ace454b0b2a115607e790f840fc8a))
* **install:** qualify release readiness and stable lookup (spec 034) ([#319](https://github.com/get2knowio/remo/issues/319)) ([94dd3e6](https://github.com/get2knowio/remo/commit/94dd3e64a8f93189980bd298c3058da60f65047b))
* issue sweep (discovery retryable flag, connector pin hint, missing-plugin install hint) ([#399](https://github.com/get2knowio/remo/issues/399)) ([478fa71](https://github.com/get2knowio/remo/commit/478fa7139e3a6787d8ecb0e8659460b70eede643))
* issue sweep (move verification safety, --json exits, terminals, list, install restore, draft releases) ([#398](https://github.com/get2knowio/remo/issues/398)) ([3c29793](https://github.com/get2knowio/remo/commit/3c29793897388a1769d69e6605a6f298cfe98538))
* issue sweep for spec 029 ([#283](https://github.com/get2knowio/remo/issues/283)) ([cb5d865](https://github.com/get2knowio/remo/commit/cb5d8657e5e4122dbcd86339ac16b4ec81d3cc92)), refs [#279](https://github.com/get2knowio/remo/issues/279) [#280](https://github.com/get2knowio/remo/issues/280) [#281](https://github.com/get2knowio/remo/issues/281)
* issue sweep for spec 032 and Home cookie ([#371](https://github.com/get2knowio/remo/issues/371)–[#375](https://github.com/get2knowio/remo/issues/375), [#383](https://github.com/get2knowio/remo/issues/383)) ([#386](https://github.com/get2knowio/remo/issues/386)) ([c5d4ff5](https://github.com/get2knowio/remo/commit/c5d4ff5a05282187e6c8089eaab026a013414f1d))
* issue sweep for spec 042 ([#378](https://github.com/get2knowio/remo/issues/378), [#379](https://github.com/get2knowio/remo/issues/379)) ([#385](https://github.com/get2knowio/remo/issues/385)) ([e63fde8](https://github.com/get2knowio/remo/commit/e63fde8130c0b1473ea3ee31060029f5a47e3aa9))
* **local:** count container tools when setup reports a change ([#423](https://github.com/get2knowio/remo/issues/423)) ([29af8d7](https://github.com/get2knowio/remo/commit/29af8d7c88469a19997cb04414d824f6be1b867f)), refs [#421](https://github.com/get2knowio/remo/issues/421)
* **local:** say the "no longer uses Zellij" note once per machine ([#425](https://github.com/get2knowio/remo/issues/425)) ([b9e1176](https://github.com/get2knowio/remo/commit/b9e11763e82fcd1e4154de6780638c18e4f4fa59))
* **local:** unpack setup downloads with plain tar so macOS setup works ([#391](https://github.com/get2knowio/remo/issues/391)) ([a248e1b](https://github.com/get2knowio/remo/commit/a248e1b13068034124ce3ac8e0d9c8b87808cb08))
* **move:** make moves between Linux and macOS hosts verify; warn on stale host scripts ([#396](https://github.com/get2knowio/remo/issues/396)) ([009bb28](https://github.com/get2knowio/remo/commit/009bb28545bb63dbfe3b8d526d623d6b9b64f2fe))
* overnight issue sweep (completion uninstall, home discovery, release hygiene) ([#395](https://github.com/get2knowio/remo/issues/395)) ([2887756](https://github.com/get2knowio/remo/commit/2887756c3b970ff76484bfdea7734d09661c612a))
* **providers:** lifecycle, persistence and registry safety (spec 036) ([#333](https://github.com/get2knowio/remo/issues/333)) ([7ad6eae](https://github.com/get2knowio/remo/commit/7ad6eae2dbb2324e66bdd1716a95e03da268077e))
* **security:** bootstrap host trust for new EC2 and Hetzner servers ([#324](https://github.com/get2knowio/remo/issues/324)) ([25bf057](https://github.com/get2knowio/remo/commit/25bf057b126d7328f3b98d25798ac2ac21061238))
* **security:** verify host and workspace trust (spec 035) ([#320](https://github.com/get2knowio/remo/issues/320)) ([55f8233](https://github.com/get2knowio/remo/commit/55f8233abde29b8aa67c14b57dda8d9b93fedfa0))
* **self-update:** flush before the installer runs; drop the remo-cli executable ([#294](https://github.com/get2knowio/remo/issues/294)) ([acb88d8](https://github.com/get2knowio/remo/commit/acb88d8d61bbeb902c1cd8e654caabb955e3f588))
* **session-shell:** keep a shared devcontainer running on session exit ([#303](https://github.com/get2knowio/remo/issues/303)) ([fe6762d](https://github.com/get2knowio/remo/commit/fe6762dfd71fd245e1a0fa7141bfc8160c2c8442))
* **term:** bring open sessions and copied-in tools up to date after an upgrade ([#417](https://github.com/get2knowio/remo/issues/417)) ([3e89225](https://github.com/get2knowio/remo/commit/3e89225d31aa8018b6ca3ccd183066d2c254a40a)), refs [#416](https://github.com/get2knowio/remo/issues/416)
* **term:** run remo's tmux with -u so a container without a UTF-8 locale shows Unicode ([#392](https://github.com/get2knowio/remo/issues/392)) ([e8fed31](https://github.com/get2knowio/remo/commit/e8fed312b5217b2a7a328f9a901e87cc614337aa))
* **term:** turn destroy-unattached off before a viewer detaches ([#414](https://github.com/get2knowio/remo/issues/414)) ([0b7321b](https://github.com/get2knowio/remo/commit/0b7321b4833d099d78615d138a0d2dba842fed1d)), refs [#413](https://github.com/get2knowio/remo/issues/413)
* **tests:** make the forged-signature check in test_cookie_checks always forge ([#340](https://github.com/get2knowio/remo/issues/340)) ([f872030](https://github.com/get2knowio/remo/commit/f87203054f70f20c9c87e2e0ab2153f83d4f0e25))

## [4.4.2](https://github.com/get2knowio/remo/compare/v4.4.1...v4.4.2) (2026-10-04)


### Bug Fixes

* **ansible:** pin zellij's socket directory so every entry point sees one namespace ([#240](https://github.com/get2knowio/remo/issues/240)) ([bc533b3](https://github.com/get2knowio/remo/commit/bc533b3ff7d6c42e9a7a306e715cdc77c5c02642))
* **ansible:** stop every devcontainer for a project, not a newline-joined one ([#239](https://github.com/get2knowio/remo/issues/239)) ([24b9edd](https://github.com/get2knowio/remo/commit/24b9eddb7954acfb2741c1de9e89ebe2e2bf3ac5))

## [4.4.1](https://github.com/get2knowio/remo/compare/v4.4.0...v4.4.1) (2026-09-30)


### Bug Fixes

* **install:** upgrade an existing install instead of silently doing nothing ([#236](https://github.com/get2knowio/remo/issues/236)) ([b3dac8c](https://github.com/get2knowio/remo/commit/b3dac8ce51e99300129e4e21bbf946a63a4f1cc8))

## [4.4.0](https://github.com/get2knowio/remo/compare/v4.3.6...v4.4.0) (2026-09-30)


### Features

* **ansible:** make deacon the default devcontainer runtime via a host-resolved `auto` (spec 026) ([#214](https://github.com/get2knowio/remo/issues/214)) ([68ae66f](https://github.com/get2knowio/remo/commit/68ae66f6172d41268bac7e38fcdd1cd167339d53))
* **ci:** build promotable RC wheels and attach them to a GitHub pre-release ([#198](https://github.com/get2knowio/remo/issues/198)) ([1192454](https://github.com/get2knowio/remo/commit/11924549f7c740ed30b852cb873e728a5ca590b6))
* **ci:** publish the remo-web image for a pre-release (rc-image.yml) ([#199](https://github.com/get2knowio/remo/issues/199)) ([5780f3b](https://github.com/get2knowio/remo/commit/5780f3b4ade70b9b1e7eaea95acfd73024150623))
* **connector:** SSM connector — remo-attach session document, launcher, enrollment (spec 025) ([#206](https://github.com/get2knowio/remo/issues/206)) ([3f020ee](https://github.com/get2knowio/remo/commit/3f020ee0c99ff934d6d2f2910168750fb1bf5c4f))
* **providers:** entry-point provider discovery and a descriptor-driven registry parse side (spec 027) ([#215](https://github.com/get2knowio/remo/issues/215)) ([ea73786](https://github.com/get2knowio/remo/commit/ea73786c54d72990e2ebc6e1ecc2f62f9b0ddb7f))
* **release:** publish the RC container image by default ([#230](https://github.com/get2knowio/remo/issues/230)) ([6292ffe](https://github.com/get2knowio/remo/commit/6292ffe1d3730dd7b9f3ba5b37789fc457a27a6e))
* **web:** console host management + bi-directional registry sync (remo web sync) ([#189](https://github.com/get2knowio/remo/issues/189)) ([dbae890](https://github.com/get2knowio/remo/commit/dbae89091eff3261ae3078a0829783e8b4157cd8))
* **web:** host detail page, maintenance surface, and rail favorites ([#187](https://github.com/get2knowio/remo/issues/187)) ([a25e5e5](https://github.com/get2knowio/remo/commit/a25e5e5cb83424fd0ac6b85cf67933977292cf4b))
* **web:** read-only console diagnostics snapshot (Settings + window.__remo) ([#184](https://github.com/get2knowio/remo/issues/184)) ([08faed5](https://github.com/get2knowio/remo/commit/08faed56eb28e0949826413fd3ce7932df65f1b3))
* **web:** tolerate intermittent instance connectivity in the console (spec 024) ([#205](https://github.com/get2knowio/remo/issues/205)) ([680dbf7](https://github.com/get2knowio/remo/commit/680dbf7f195f204e75ca8ca2ce0a8973679951c3))


### Bug Fixes

* **cli:** refuse native Windows with an actionable message, not a traceback ([#226](https://github.com/get2knowio/remo/issues/226)) ([e2a596a](https://github.com/get2knowio/remo/commit/e2a596aea68b3ab45cac20c19d3be9c7e0916dec))
* **connector:** cap the remo-attach target pattern at {1,1000} for SSM's RE2 engine (spec 025) ([#213](https://github.com/get2knowio/remo/issues/213)) ([e680e26](https://github.com/get2knowio/remo/commit/e680e2652e8382862fdc70a6e549ed6a1ca64698))
* **install:** install pre-releases from GitHub, not from a PyPI flag ([#227](https://github.com/get2knowio/remo/issues/227)) ([93353af](https://github.com/get2knowio/remo/commit/93353af0efb7c05be9bc1307ebc2cec84567a2ce))
* **release:** anchor pre-release tag detection instead of substring matching ([#229](https://github.com/get2knowio/remo/issues/229)) ([afb0a70](https://github.com/get2knowio/remo/commit/afb0a70736b58384399be7de4bb3d61018d74d4d))

## [4.3.6](https://github.com/get2knowio/remo/compare/v4.3.5...v4.3.6) (2026-08-16)


### Bug Fixes

* **web:** let macOS users select terminal text while a TUI owns the mouse ([#181](https://github.com/get2knowio/remo/issues/181)) ([84285e8](https://github.com/get2knowio/remo/commit/84285e8aa4414b225bfe2f820d6fc2d1cdb70103))

## [4.3.5](https://github.com/get2knowio/remo/compare/v4.3.4...v4.3.5) (2026-08-16)


### Bug Fixes

* **cli:** check the tools version on added SSH hosts too ([#178](https://github.com/get2knowio/remo/issues/178)) ([#179](https://github.com/get2knowio/remo/issues/179)) ([1727b72](https://github.com/get2knowio/remo/commit/1727b724faef9b5b994640c41e80c3ebb550d240))

## [4.3.4](https://github.com/get2knowio/remo/compare/v4.3.3...v4.3.4) (2026-08-15)


### Bug Fixes

* **ansible:** make devcontainers buildable where nested overlayfs is refused ([#173](https://github.com/get2knowio/remo/issues/173)) ([d500ff0](https://github.com/get2knowio/remo/commit/d500ff0e6ee397822be36d6c2de4d6489f47aa2c)), closes [#160](https://github.com/get2knowio/remo/issues/160) [#171](https://github.com/get2knowio/remo/issues/171)
* **web:** re-assert the terminal size so a dropped resize self-heals ([#174](https://github.com/get2knowio/remo/issues/174)) ([78b1dd4](https://github.com/get2knowio/remo/commit/78b1dd435a7305006c97eddf6817eaa624f9ab5b))
* **web:** rename trusted_store so CodeQL stops reading a path as a secret ([#168](https://github.com/get2knowio/remo/issues/168)) ([d370ab6](https://github.com/get2knowio/remo/commit/d370ab661f7d1d988595645b9f91cbca82cd5fa4))
* **web:** the push/adopt defect trio ([#157](https://github.com/get2knowio/remo/issues/157), [#158](https://github.com/get2knowio/remo/issues/158), [#159](https://github.com/get2knowio/remo/issues/159)) ([#166](https://github.com/get2knowio/remo/issues/166)) ([fe4bf31](https://github.com/get2knowio/remo/commit/fe4bf31d1acb8f9ca1efa5bddeee4f23e33668ee))

## [4.3.3](https://github.com/get2knowio/remo/compare/v4.3.2...v4.3.3) (2026-08-06)


### Bug Fixes

* **test:** make `npm run test:e2e` actually runnable ([#151](https://github.com/get2knowio/remo/issues/151)) ([050f71a](https://github.com/get2knowio/remo/commit/050f71a48965e67c2a410e4c2c09f5f20c8ce8e3))

## [4.3.2](https://github.com/get2knowio/remo/compare/v4.3.1...v4.3.2) (2026-08-05)


### Bug Fixes

* **ci:** stop release-please failing on every release ([#147](https://github.com/get2knowio/remo/issues/147)) ([1e78e8d](https://github.com/get2knowio/remo/commit/1e78e8dc65f36c8f8f143a7e9eb77dbd5749b69f))

## [4.3.1](https://github.com/get2knowio/remo/compare/v4.3.0...v4.3.1) (2026-08-05)


### Bug Fixes

* three defects found while building `remo configure` ([#144](https://github.com/get2knowio/remo/issues/144)) ([608a914](https://github.com/get2knowio/remo/commit/608a9146560b9e1bf0e45811ce76a0c517dafa45))

## [4.3.0](https://github.com/get2knowio/remo/compare/v4.2.0...v4.3.0) (2026-08-05)


### Features

* **cli:** configure manually-added SSH hosts with `remo configure` ([#143](https://github.com/get2knowio/remo/issues/143)) ([4a34f70](https://github.com/get2knowio/remo/commit/4a34f70674f9afd85f92529ac119cc97a015f3a0))


### Bug Fixes

* **web:** stop three light themes printing invisible text ([#141](https://github.com/get2knowio/remo/issues/141)) ([a1c2bea](https://github.com/get2knowio/remo/commit/a1c2bea06c13503fe6c623f2f18483c862c20b46))

## [4.2.0](https://github.com/get2knowio/remo/compare/v4.1.0...v4.2.0) (2026-08-05)


### Features

* **web:** flatten a tiling from ⊞, and hide terminal headers wholesale ([#139](https://github.com/get2knowio/remo/issues/139)) ([e5890f0](https://github.com/get2knowio/remo/commit/e5890f031c214b835ec8eab9ff85e8e343c12832))
* **web:** choose the tiling split (40/60, 45/55 or 50/50) from Settings — applied live to a tiling you already have ([#139](https://github.com/get2knowio/remo/issues/139)) ([89f6ee7](https://github.com/get2knowio/remo/commit/89f6ee7))
* **web:** the tiling control now appears in every mode; from a single view it rebuilds the grid with that terminal as the master ([#139](https://github.com/get2knowio/remo/issues/139)) ([977a1d5](https://github.com/get2knowio/remo/commit/977a1d5))

## [4.1.0](https://github.com/get2knowio/remo/compare/v4.0.1...v4.1.0) (2026-08-04)


### Features

* **web:** tile a terminal to a pane edge as a master area ([#137](https://github.com/get2knowio/remo/issues/137)) ([41802fb](https://github.com/get2knowio/remo/commit/41802fb17ae5741918a31ee9d662aa90808ebb9a))

## [4.0.1](https://github.com/get2knowio/remo/compare/v4.0.0...v4.0.1) (2026-08-03)


### Bug Fixes

* **web:** let the terminal-theme menu scroll instead of being clipped ([#134](https://github.com/get2knowio/remo/issues/134)) ([ffb34e7](https://github.com/get2knowio/remo/commit/ffb34e72cc9d1744130130934538d38af217ec73))
* **web:** make Remo Light's white family visible — `white` and `brightWhite` were 1.27:1 and 1.09:1 against the background, hiding dim and bold text ([#134](https://github.com/get2knowio/remo/issues/134)) ([c5bc07a](https://github.com/get2knowio/remo/commit/c5bc07a7))

## [4.0.0](https://github.com/get2knowio/remo/compare/v3.1.0...v4.0.0) (2026-08-03)


### ⚠ BREAKING CHANGES

* **web:** drop the ghostty-web renderer, leaving xterm.js as the engine ([#130](https://github.com/get2knowio/remo/issues/130))
* **providers:** `remo proxmox`'s `--node-user` flag is now `--host-user`, on every verb that took it (create, upgrade, resize, tag, destroy, sync, info, host bootstrap). Scripts passing `--node-user` will fail with a Click "no such option" error naming the new spelling. Separately, a container whose registry entry has no recorded host user is now reached via ssh_config rather than as root — matching how create reached it.

### Features

* **web:** give the console a light/dark mode and selectable terminal themes ([#129](https://github.com/get2knowio/remo/issues/129)) ([7905c4b](https://github.com/get2knowio/remo/commit/7905c4b4f4d94403cc4a48c7a9858776774bf47c))


### Bug Fixes

* **ansible:** stop provisioning failing when GitHub rate-limits the zellij lookup ([#132](https://github.com/get2knowio/remo/issues/132)) ([cda5d0b](https://github.com/get2knowio/remo/commit/cda5d0b748bc90bb685b28510645d4fe29c35061))
* **ansible:** survive the SSM reconnect after the UID-1000 swap ([#133](https://github.com/get2knowio/remo/issues/133)) ([1a76f92](https://github.com/get2knowio/remo/commit/1a76f92107e3bd6fb7bfce60e51a0d284a0f4dcf))
* **devcontainer:** point CLAUDE_CONFIG_DIR at the mounted ~/.claude ([#125](https://github.com/get2knowio/remo/issues/125)) ([b9da45d](https://github.com/get2knowio/remo/commit/b9da45ddc4ed6f513a895e54de9e2e0dd16fe436))
* **providers:** spell the Proxmox node login `--host-user`, and record it honestly ([#124](https://github.com/get2knowio/remo/issues/124)) ([830d4d6](https://github.com/get2knowio/remo/commit/830d4d65ecab5c9e78b019323b3ad8b9d926f474)), closes [#106](https://github.com/get2knowio/remo/issues/106) [#107](https://github.com/get2knowio/remo/issues/107)
* **release:** keep uv.lock's version in step with the release bump ([#126](https://github.com/get2knowio/remo/issues/126)) ([137fa55](https://github.com/get2knowio/remo/commit/137fa55dead73c2da07037d22480e788332f9bb3))
* unwedge apt, stop authorized_keys being clobbered, and self-heal `remo web push` ([#123](https://github.com/get2knowio/remo/issues/123)) ([679fab9](https://github.com/get2knowio/remo/commit/679fab9f84b90fa33d3ef6eb2f58e568430c9fd9))
* **web:** make the console's background poll actually re-run discovery ([#128](https://github.com/get2knowio/remo/issues/128)) ([6d18d37](https://github.com/get2knowio/remo/commit/6d18d374023b2d6f1dccf4535016d00bfde92b12))
* **web:** recover from an expired access-proxy session without a manual reload ([#131](https://github.com/get2knowio/remo/issues/131)) ([3ce3e8e](https://github.com/get2knowio/remo/commit/3ce3e8ea9c1ab3c568b128356e5884631465df9f))


### Code Refactoring

* **web:** drop the ghostty-web renderer, leaving xterm.js as the engine ([#130](https://github.com/get2knowio/remo/issues/130)) ([c3e9170](https://github.com/get2knowio/remo/commit/c3e917044c756e1138817b70380177d636824ab2))

## [3.1.0](https://github.com/get2knowio/remo/compare/v3.0.0...v3.1.0) (2026-07-29)


### Features

* **cli:** warn when fish won't autoload the completion we just wrote ([#118](https://github.com/get2knowio/remo/issues/118)) ([759780d](https://github.com/get2knowio/remo/commit/759780d1eab3b39409cd315e22bd16ad0ab126ab))

## [3.0.0](https://github.com/get2knowio/remo/compare/v2.2.0...v3.0.0) (2026-07-28)


### ⚠ BREAKING CHANGES

* **cli:** `remo <provider> update` no longer exists (replaced by `upgrade`/`resize`/`tag`); flat `remo incus bootstrap` and `remo proxmox bootstrap` no longer exist (moved to `remo <type> host bootstrap`, with the host now positional instead of `--host`); the incus `--user` flag is renamed `--host-user` and the proxmox `--user` flag is renamed `--node-user`. No shim or alias is provided for any of these.
* removed the --yes/-y flag on `remo <provider> create` for all four providers. It never had any effect — creation has no confirmation prompt to skip. Remove it from scripts; no replacement is needed. --yes continues to work on destroy, sync, snapshot restore, snapshot delete, and remo remove.

### Features

* /release skill + dev-build workflow (cross-machine RC/dev wheels, no PyPI) ([#79](https://github.com/get2knowio/remo/issues/79)) ([bb0dc89](https://github.com/get2knowio/remo/commit/bb0dc891c23fd4239260cae3bc13dafe44154fb2))
* **add:** provider-neutral `remo add`/`remo remove` for SSH-reachable hosts (014) ([#77](https://github.com/get2knowio/remo/issues/77)) ([14b06dd](https://github.com/get2knowio/remo/commit/14b06dd994e71df0fe4d407459116aba1eecc9bb))
* **ci:** use a GitHub App token for release-please (fallback to PAT/GITHUB_TOKEN) ([#83](https://github.com/get2knowio/remo/issues/83)) ([5eb6848](https://github.com/get2knowio/remo/commit/5eb6848d2e12b9e5412b3302b51df49bf3d225e9))
* **cli:** add `completion install`, harden the fish script and stamp its version ([#112](https://github.com/get2knowio/remo/issues/112)) ([ab9c800](https://github.com/get2knowio/remo/commit/ab9c800cfecf7b050026605422de7e9e74f83632))
* **cli:** split `update` into `upgrade`/`resize`/`tag`, move `bootstrap` under `host` ([#111](https://github.com/get2knowio/remo/issues/111)) ([852461c](https://github.com/get2knowio/remo/commit/852461cfe87719b90c7ca68e639d7c365089b42b))
* **incus/proxmox:** tag managed containers and filter sync by default ([#76](https://github.com/get2knowio/remo/issues/76)) ([bd45b0c](https://github.com/get2knowio/remo/commit/bd45b0c10ab9fb350b890fc3c4fb00f77e42adaa))
* **providers:** formal provider abstraction — descriptor + Protocol + CLI factory (018) ([#90](https://github.com/get2knowio/remo/issues/90)) ([11196dc](https://github.com/get2knowio/remo/commit/11196dc020668f79a4459f642d6af06fb1cef981)), closes [#87](https://github.com/get2knowio/remo/issues/87)
* **registry:** versioned structured host registry (registry v2) ([#85](https://github.com/get2knowio/remo/issues/85)) ([2a3d92e](https://github.com/get2knowio/remo/commit/2a3d92e1b24f99523223e6b5a5d8f611a38ea53a))
* **sync:** shared reconcile engine across all four providers (016) ([#88](https://github.com/get2knowio/remo/issues/88)) ([fb58da3](https://github.com/get2knowio/remo/commit/fb58da35fcfeb93bd03380a3b9d266e6001a0718))
* **web:** schema-derived frontend types + drift checks (020) ([#99](https://github.com/get2knowio/remo/issues/99)) ([f13d667](https://github.com/get2knowio/remo/commit/f13d6678afd35b7a952fc8ec55cd4fc15c2f252b))
* **web:** unify push flow, offline drift, revocation & flap detection (017) ([#89](https://github.com/get2knowio/remo/issues/89)) ([f9863c6](https://github.com/get2knowio/remo/commit/f9863c6780f16b166c0344e7bab740daa67b53ec))


### Bug Fixes

* **ansible:** retry Docker apt refresh + install to survive repo-index flakiness ([#91](https://github.com/get2knowio/remo/issues/91)) ([d0794f2](https://github.com/get2knowio/remo/commit/d0794f2ef4b9a65d3c0fff59e9a7586df801458b))
* **ansible:** vendor NodeSource signing key, retry remaining key downloads ([#110](https://github.com/get2knowio/remo/issues/110)) ([6d7ebbf](https://github.com/get2knowio/remo/commit/6d7ebbfaed2cab2d0baccc3dffae3a049a59a9b1)), closes [#109](https://github.com/get2knowio/remo/issues/109)
* **ci:** fall back to GITHUB_TOKEN in release-please so it works without the PAT ([#80](https://github.com/get2knowio/remo/issues/80)) ([212aa6d](https://github.com/get2knowio/remo/commit/212aa6d3a260be33020617fb2b1f0fafbecbf932))
* **ci:** read registry.json (v2) in aws smoke SSM step, not legacy known_hosts ([#92](https://github.com/get2knowio/remo/issues/92)) ([2c0c283](https://github.com/get2knowio/remo/commit/2c0c28391775be157320a8ea7dbbf3ea8ef0f05e))
* **ci:** scope release-please to pyproject.toml only (leave __init__.py sentinel) ([#82](https://github.com/get2knowio/remo/issues/82)) ([00e750a](https://github.com/get2knowio/remo/commit/00e750a8d4be516e533a51849d1eaa0ff612cc4f))
* **cli:** detect the shell you're typing into, not $SHELL ([#115](https://github.com/get2knowio/remo/issues/115)) ([cb6803f](https://github.com/get2knowio/remo/commit/cb6803febe87a345ecfb69f8a4d3af3d828cfd44))
* **providers:** stop `remo shell` from touching the hypervisor, and say which machine `--user` means ([#105](https://github.com/get2knowio/remo/issues/105)) ([35c06bd](https://github.com/get2knowio/remo/commit/35c06bdcb6c504db4306805b716be66d88a3e87b))
* **skill:** repair three broken commands in the release skill ([#104](https://github.com/get2knowio/remo/issues/104)) ([3f5aef2](https://github.com/get2knowio/remo/commit/3f5aef2ad45588952a421145d31ccb865a10e0f0))


### Miscellaneous Chores

* dependency, dead-code & documentation hygiene pass (019) ([#95](https://github.com/get2knowio/remo/issues/95)) ([866f413](https://github.com/get2knowio/remo/commit/866f413620c4309148e5c9f21251ce186f18343d))

## Changelog

All notable changes to this project are documented in this file.

From version 2.3.0 onward this file is maintained automatically by
[release-please](https://github.com/googleapis/release-please) from Conventional
Commit messages; see [CONTRIBUTING.md](./CONTRIBUTING.md#release-process). Entries
for 2.2.0 and earlier live in the [GitHub Releases](https://github.com/get2knowio/remo/releases).
