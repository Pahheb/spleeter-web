# Stem Fission progress

Started from 091b7ce, including the persistent queue and all integration work. Target only the isolated precision preview. Keep logs and raw signals outside Git in ../perfdata/fission. Use the existing 88°C GPU, 92°C CPU and 4 GiB available memory abort limits. Avoid further heavy DeFormer trials on this laptop.

## Investigation

Meta source 68b464ecb92f6d6b60747e52a46279b77e401db5, weights 42d524af9997186360cc6a5dcc227c6100ac178a. The preview has Python 3.11.14, AMD torch 2.15.0 and torchaudio 2.11.1 on ROCm 10.2.0. Use the waveform API and FFmpeg. Use the official encoder and separator including all refinement passes, with a durable boundary after a whole window. Small and Dereverb have no iterative passes. Large and Dereverb encoders differ. Next validate installation and Small.

## Provisioning

The pinned optional ROCm package imported with the original AMD wheels. Both Small weights passed size and full SHA-256 verification. The first unpaced four-second BF16 trial loaded in 0.835 s and stopped at 88°C GPU before completion. Use benchmark-only pacing for an isolated reference. Never infer speed or quality from an aborted run.
