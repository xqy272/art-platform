The optional effect worker uses the upstream [EffekseerForWebGL 1.70e](https://github.com/effekseer/EffekseerForWebGL/releases/tag/170e) runtime. The unmodified JS and WASM are extracted from its release archive. The upstream MIT license is included as `EFFEKSEER_LICENSE`. The release archive and extracted files are pinned by SHA-256.

The curated [EffectMaterials](https://github.com/effekseer/EffectMaterials) presets and their textures are CC0. `ef_fire01` and `ef_fire02` are by KTK_kumamoto; `ef_parts_hit01` is by Effekseer. The exact source tree and Git blob identities are in `runtime.lock.json`. The installer fetches only the files required by these presets.

`presets/Fire01.png` and `presets/Explosion25.png` are unmodified CC0 sprite atlases by **Soluna Software**, from [Lots of game effects](https://opengameart.org/content/lots-of-game-effects). The lock records their SHA-256, cell layout, anchors and source timing. The projectile aligns the atlas to the direction of travel. The explosion omits the dim beat between the first flash and the expanding fireball. Both are sampled by the same worker and exported through the normal transparent sequence contract.

The worker uses the installed Playwright Core library to drive a sandboxed, temporary browser. Playwright Core carries its own license in the npm package. No browser or renderer code is downloaded at task time.
