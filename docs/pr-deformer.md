## Motivation

Expose Meta DeFormer's twelve instruments without multiplying the number of entries in the separator picker. Keep existing mixes, playback and storage usable.

## Changes

* Add an opt-in, revision-pinned inference adapter, locked atomic downloads and verified offline reuse of all four official checkpoints.
* Select a checkpoint and one of three variants in either creation form. The variants are **4-stem**, **6-stem (guitar + piano)** or **12-stem (all)**. Static mixes retain their instrument checkboxes. Saved mixes display the checkpoint and variant with an optional LowMem suffix. The model tooltip shows the file format.
* Group in FP32 before encoding, preserving relative stem levels. Use Meta's fixed four-second window and CPU overlap-add.
* Keep legacy fields and URLs. Migration 0014 adds a canonical static selection, child file rows and separate static uniqueness indexes. Support recovery, cancellation, individual files and a streaming ZIP.
* Offer a per-job ZFTurbo LowMem switch with `DEFORMER_ZFTURBO=1`. The build verifies the pinned CC BY-NC adapter, license and notice. No training package is needed.
* Load native stems selectively and render DeFormer custom exports with local FFmpeg. Preserve floating-point peaks on WAV exports. Older models retain browser export.

This branch includes the shared separation runner and lightweight test workflow. It runs independently of the AMD work. See `docs/deformer.md` for the build overlays, offline settings and API.

## Dependencies and license

The default build excludes the external package and weights. Add `docker-compose.deformer.yml` after the local build overlays and rebuild the API, frontend and slow worker. Meta's code and weights are [CC BY-NC 4.0](https://github.com/facebookresearch/DeFormer/blob/23e0b72043e043aa1e42f971c7fc40c1489ec874/LICENSE). Keep enabled images private pending distribution review. The application remains MIT.

## Verification

* Django checks, migration consistency, migration from populated 0013 and 21 local tests passed, including opt-in audio checks. CI uses synthetic fixtures without model downloads.
* Ran all four official checkpoints on CPU. Chromium exercised the 4/6/12 selectors and a twelve-stem job, playback, mute, solo, volume, unload, WAV mixdown and ZIP.
* Verified the optional single-slot decoder against the original on a small CPU network. A separate combined deployment tested S on an AMD GPU with identical twelve-stem output on one synthetic input and 8.3% lower peak GPU allocation. No clear speed gain.
* Production Webpack build passed. Standalone TypeScript checking still reports the upstream uploader's TS18046. No NVIDIA hardware or live cloud storage account was tested.
* On a Ryzen 7 7840HS, a four-second stereo excerpt took approximately 264 s for S and 645 s for M in single warm FP32 measurements under load. Long CPU jobs remain expensive. Unsliced equivalence was checked on a small network.

## Reviewer steps

1. Back up or copy an existing library. Migrate the copy and play an old mix.
2. Enable the overlay, choose S, select twelve outputs and submit a short mono or stereo file. Verify the selected files, solo controls, ZIP and mixdown.
3. Restart offline and create a six-stem guitar mix. Check that the same selection in a different order is rejected.
4. Cancel a running job and verify its child process exits. Run `DEFORMER_AUDIO_TESTS=1 python3.11 manage.py test api` with the optional inference package installed.

Suggested screenshots for submission are the checkpoint selector and twelve-channel mixer using a synthetic recording. No recordings or generated media are included in the branch.
