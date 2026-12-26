# Pose models for live tracking

`campy-live` runs a sleap-nn **top-down** model in two parts:

- a **centroid model** looks at the whole frame, scaled down, and finds one point on each animal;
- a **centered-instance model** looks at a square crop around each of those points and finds the body parts.

For live use both have to be much smaller than the usual SLEAP models. The standard SLEAP 1.x model for these mice took about 106 ms per set of 3 frames on the EVO-X2, over six times the 16.7 ms there is at 60 fps. The models below were trained to fit.

## How they were trained

- sleap-nn 0.3.3, one data-centre GPU (A100 or L40S) per model, about 2 minutes per epoch.
- About 1,000 labelled frames of 3 mice from several camera angles, 15 body parts.
- The centered-instance models were trained on 12 body parts, without the three tail points, because a crop that holds the tail tip has to be much larger. sleap-nn 0.3.3 won't train on a subset of a skeleton's parts, so the tail points were removed from a copy of the labels file.
- Batch size 4, the same augmentation for every model, a fixed random seed, so models differ only in the settings being compared.
- Both models of a pair were trained with the cameras' frame size, 1024x1280, as `max_height` / `max_width`.

### Check two settings when you reuse an old config

The SLEAP GUI's "Reuse config" keeps two settings from the old model that its Training Configuration dialog doesn't show. Either one can spoil a model or stop the training.

- **The frame size, `data_config.preprocessing.max_height` / `max_width`.** sleap-nn first fits every frame into this size, enlarging it and padding it with black if it's bigger than the frame, and only then applies the input scale. An old config keeps the frame size of the project it came from. Reused on 1024x1280 frames, a 1360x1680 setting enlarged every frame 1.31 times: the "0.13" input scale was really 0.17, and a 192 px crop held only 146 px of the frame. sleap-nn says so at the start of training, often many times: `Input image size (1024x1280, HxW) does not match the configured max_height/max_width (1360x1680); frames will be upscaled and padded on every call`. The cure is to set both to the cameras' frame size (or to `null`, for the largest video in the labels file). To keep what the model sees, multiply the input scale by the same factor: on these frames, 0.17 without the enlargement gives the same 176x224 model input as 0.13 with it.
- **Use the same frame size in both models.** In top-down tracking, sleap-nn and `campy-live` cut the crops from frames sized for the centroid model. If the two models were trained with different frame sizes, the centered-instance model gets mice larger or smaller than the ones it learned on.
- **The part names, `model_config.head_configs.centered_instance.confmaps.part_names`.** sleap-nn 0.3.3 takes only the skeleton's node names, all of them and in the same order, or `null` (the whole skeleton). A config from a project whose nodes had other names (`Shoulder_L` where the skeleton says `Shoulder_left`) stops the training at once: `part_names must exactly match the skeleton's node names (in order)`.

For both, open a corrected config file instead of reusing the old model: in the Training Configuration dialog, choose "Select training config file..." from the configuration list and open a sleap-nn `.yaml` with `max_height`, `max_width` and `part_names` set as above.

**Training from the SLEAP GUI is slower than it needs to be, most of all on Windows.** So that its Stop button works, sleap-nn 0.3.3 (as SLEAP 1.6.5 runs it from the GUI) waits up to 10 ms for a stop message after every training step: `socket.poll(self.timeout, ...)` in `TrainingControllerZMQ.on_train_batch_end` (`sleap_nn/training/callbacks.py`). The config's `trainer_config.zmq.controller_polling_timeout` says microseconds, but ZeroMQ counts milliseconds, and the value isn't passed on, so it is always 10 ms. On Windows the wait rounds up to the system timer's 15.6 ms (measured on the Dell Precision 7875: median 15.7 ms). Training from the command line, without the GUI, doesn't wait. With a small model that is most of the time: a centroid model (input scale 0.13, 16 filters, max stride 8, batch 4) on the Precision's RTX 6000 Ada took 7.8 s per 239-step epoch, and the GPU sat at a low clock, its driver taking it for idle. Holding the GPU clock up (`nvidia-smi -lgc`) didn't speed it up. With the wait changed to `socket.poll(0, ...)` in the installed sleap-nn (the Stop button still works), the same training took 3.4–3.6 s per epoch from the fifth to the sixtieth epoch (5.6 s for the first three), 2.2 times as fast (29 October). From epoch 61 on it took 6.1–6.3 s, with each of the 6 data-loader processes using a full CPU core and nothing else running on the machine; why is not known yet (it began when the GPU clock was locked, but didn't end when the lock was removed). The two runs, same settings and seed, didn't end alike: the run without the wait cut its learning rate at epoch 30 rather than 75 and stopped early at epoch 92 rather than 191, with a best validation loss of 4.1e-4 against 1.9e-4 (average error 1.63 px against 1.46 px, the same precision and recall). The change touches no calculation, and training on a GPU is never exactly repeatable, so this is most likely the learning-rate schedule reacting to noise, but one run of each can't show it. Reinstalling or updating SLEAP undoes the change.

SLEAP 1.6.6 (sleap-nn 0.3.5) still waits after every step. A fix is proposed upstream in [talmolab/sleap-nn#824](https://github.com/talmolab/sleap-nn/pull/824): it treats the config's value as microseconds, as documented, so the default doesn't wait at all.

**Set "Dataloader Workers" in the GUI's Training Configuration dialog.** In SLEAP 1.6.6 the box sits next to "Data Pipeline", goes from 0 to 16, and starts at 0. At 0, the training process itself rotates, scales and resizes every image between steps, and the GPU waits. A centroid model (input scale 0.25, 16 filters, max stride 8, output stride 1, batch 4, 200 steps per epoch, images cached in memory) on the Dell Precision 7875's RTX 6000 Ada took a median 22.7 s per epoch with 0 workers and 2.7 s with 12, 8.5 times as fast, with the same settings otherwise (29 October). With 0 workers the GPU was busy only 27–42% of the time, at 360–540 MHz instead of its 2505 MHz, its driver taking it for idle. Use 8 or more; with images cached in memory, each worker holds its own copy of them, so the copies need RAM (about 260 MB per worker for 200 frames of 1024x1280).

### A large package from the SLEAP GUI (30,000 labeled frames)

Measured on 30 October on the Dell Precision 7875 (RTX 6000 Ada, SLEAP 1.6.6, sleap-nn 0.3.5, with the 10 ms wait above removed), with an 11.3 GB package on its local SSD: 30,869 labeled frames in 1,068 videos, 48,535 labeled frames counting predictions, 61,371 labeled instances, almost all frames 1024x1280, batch 4, 12 workers. One run of each stage. The table is the first run, from the GUI, which trained on a JPEG cache; the retrain on the original images is further down.

| Stage | Time |
|---|---|
| Opening the package in the GUI | about 8 s, 150 MB read (the images aren't loaded) |
| Predict > Run Training, until the dialog appears | **12 min 21 s**, one CPU core, nothing read from disk |
| Pressing Run to the first step | about 5 min each model: loading the labels and writing `labels_gt` about 16 s (centroid), caching images about 1 min 40 s, starting 24 workers one at a time about 3 min |
| Centroid (scale 0.25, 16 filters, max stride 16, output stride 2, 1.95M parameters, 200 steps per epoch) | 63 steps/s; about 11 s per epoch, of which 8.4 s is validation; 193 epochs in 36 min; 37% GPU busy |
| Centered instance (crop 450, 24 filters, max stride 64, output stride 2, 70.76M parameters, 13,802 steps per epoch) | 15.5 steps/s; about 16 min per epoch, of which about 1 min is validation; GPU busy 60% on average, about 80% between short gaps when it is idle; each training worker at 0.92 of a core |
| After the last centroid epoch | 11 min, predicting on and scoring the training and validation frames |

What this size changes:

- **The Run Training dialog freezes for minutes.** Before it appears, it counts the frames for "Random sample" by scanning every labeled frame once per video (`_sample_frames_from_pool` in `sleap/gui/learning/dialog.py`). With this package that is about 52 million checks. Each one runs an `import` inside `LabeledFrame.is_user_labeled`, which is about 6 times as slow once PySide6 is loaded (0.03 s against 0.19 s per scan, on a Mac; its copy of the Run Training path stalled at the same call). Reopening the dialog may repeat it; that wasn't tried. Reported upstream as [sleap#2909](https://github.com/talmolab/sleap/issues/2909).
- **The Data Pipeline dropdown has no effect in SLEAP 1.6.6.** The dialog returns `stream`, `cache_memory` or `cache_disk`, while `sleap/gui/config_utils.py` looks up the display names, so every choice becomes "Cache in Memory". We chose "Stream (no caching)" and the run's `initial_config.yaml` said `torch_dataset_cache_img_memory`. Its `training_config.yaml` said `torch_dataset_cache_img_disk`, because of the fallback in the next item. Set `data_pipeline_fw` in the YAML to choose for real. Reported upstream as [sleap#2910](https://github.com/talmolab/sleap/issues/2910).
- **"Cache in Memory" becomes a JPEG cache here, with only a line in the log.** On Windows each worker holds its own copy of the cache, so 12 workers would need about 596 GB (38 GB raw) against 113 GB free. sleap-nn then writes `.jpg` files instead, 1.6 GB here, saved with the imaging library's default quality, so the models train on compressed copies of the images. `data_pipeline_fw: torch_dataset` reads the original images instead; the retrain below compares the two. Reported upstream as [sleap-nn#840](https://github.com/talmolab/sleap-nn/issues/840).
- **Check `train_steps_per_epoch` when reusing a config.** It came along with the reused centroid config at 200, so an epoch saw 800 of 27,782 frames. In the centered instance config it was empty, which means every frame: 13,802 steps. At 16 minutes per epoch, 200 epochs would take about 54 hours unless training stops early. The dialog doesn't show this setting. For the centroid model, 200 was the main thing holding it back ([Training the centroid model longer](#training-the-centroid-model-longer)).
- **On a rig with cameras of different sizes, set `max_height` and `max_width` on purpose.** Left empty, they come from the largest camera's frames, and every smaller camera's frames are enlarged to that size in training, and in `campy-live` too ([Cameras of different sizes](live-tracking.md#cameras-of-different-sizes)).
- **Check `max_height` and `max_width` too.** Left empty, they come from the largest frame. A few larger frames (22 of the 3,087 validation frames, up to 1536x2048) set them to 1536x2048, so the 1024x1280 frames were enlarged 1.5 times on every call. This costs CPU, because augmentation runs on the whole enlarged frame, and it makes a crop smaller in real terms: a 450 px crop covers only 300 px of the original image. That is why the dialog warned that 20,524 of 61,371 instances would be clipped. Counting by hand gives 20,562 at 1.5 times, and 2,142 (3.5%, mostly tail tips) with no enlargement. The reused centroid config had these set to 1024 and 1280, so the two models saw frames at different sizes.
- **Validation can dominate short epochs.** 10% of this package is 3,087 frames, about 772 steps, while the centroid model trained for 200, so about 70% of each epoch was validation. A smaller validation fraction would shorten it but make the validation loss noisier, and the learning-rate schedule and early stopping follow that loss; that trade-off wasn't measured.
- **How many validation workers depends on the pipeline.** With the JPEG cache and 12 of each, the validation workers used 0.05 of a core each during centered instance training, and each one costs several seconds to start and 2.7 GB of committed memory. Reading the original images, 4 validation workers were too few (below). The worker count for validation alone needs the YAML (`val_data_loader.num_workers`), because the dialog has one box for both.
- **The centroid model's epochs can slow down partway, and the GPU clock is the likely cause.** In the retrain below, epochs went from 12.1 to 16.3 s at epoch 84 and stayed there. At that moment the GPU clock fell from about 2110 to about 1550 MHz, 36% less, and validation took 36% longer. The GPU was about 35% busy and cooling down, so this looks like the lower clock a part-time load can settle at, not overheating. In the JPEG run, epochs went from 10.3 to 11.4 s at epoch 70 and stayed there; the clock wasn't checked for that one.

**Retraining on the original images.** Same package, split (seed 0) and machine, started with a script rather than the GUI, on 30 and 31 October. The config set `data_pipeline_fw: torch_dataset`, 12 training and 4 validation workers. The centered instance model also set `max_height: 1024` and `max_width: 1280`, so frames aren't enlarged, and `train_steps_per_epoch: 2000`. The larger frames (348 of the 30,869, 1.1%) are shrunk to that size, which wasn't looked at separately. Starting took about 2.5 min per model, against about 5.

| Model | Speed | Time |
|---|---|---|
| Centroid, as above | 12.1 s per epoch, of which 9.9 s is validation (16.3 and 13.4 s after the clock fell) | 196 epochs in 48 min, then 11 min of scoring |
| Centered instance, 2,000 steps per epoch | 18–20 steps/s; about 285 s per epoch, of which 175 s is validation | 192 epochs in 15 h 18 min (stopped early, best at epoch 174), then 7 min of scoring |

Scored on the validation frames at the end of each run:

| Centroid | JPEG cache | Original images |
|---|---|---|
| Precision / recall / F1 | 0.919 / 0.916 / 0.917 | 0.929 / 0.920 / 0.924 |
| Error average / p50 / p95 | 9.31 / 7.27 / 27.7 px | 9.38 / 7.22 / 27.8 px |
| Best validation loss | 4.26e-4 | 4.29e-4 |

| Centered instance | JPEG cache, enlarged 1.5 times, stopped by hand; best at about 28,000 steps | Original images, not enlarged; best at about 348,000 steps |
|---|---|---|
| mOKS / mAP (OKS) | 0.609 / 0.309 | 0.836 / 0.667 |
| Error p50 / p95 / p99 | 2.28 / 16.0 / 92.7 px | 1.76 / 11.3 / 30.7 px |
| Within 5 px / 10 px | 58.6% / 67.8% | 80.2% / 89.7% |
| Body parts found, of those labeled visible | 74.5% | 95.7% |

- **The centroid difference is small.** It is one run of each, so it may be no more than run-to-run variation. Position error didn't change.
- **The centered instance table doesn't measure JPEG against original images.** The two runs differ in image format, in enlargement (which clips far more body parts) and in training length: the JPEG run was stopped after two full passes through the data and part of a third. At about 28,000 steps the two were close by the check run during training: mOKS 0.617 for the new run against 0.613, and 70.4% against 67.7% within 10 px. So most of the gain above comes from training longer, and those two numbers still mix format and enlargement.
- **Each model was scored alone** in the table above, not with the two chained as they run on new frames. The chained scores are below.
- **The last third of the centered instance run added almost nothing.** By the check run during training, mOKS was 0.778 at epoch 50 (4 h), 0.835 at epoch 100 (7.9 h), 0.840 at epoch 125 (9.9 h) and 0.841 at epoch 192 (15.2 h). Its largest late gain came between epochs 75 and 100, when the learning rate first dropped. A stricter early stopping setting would have saved about 5 hours (replayed on this log below, under [Checking a config before a long run](#checking-a-config-before-a-long-run)).
- **With original images, validation is the slow part.** 4 workers managed about 35 crops/s, while the GPU sat at 11–32%, so 175 of each 285 s went to validation. During training it was 75–80% busy. 12 validation workers brought it to 50 s (measured below).

**The two models chained, as they run on new frames.** The centroid model finds each animal, and the centered instance model then places its body parts in a crop around that point. Scored alone, the centered instance model is handed crops centred on the labelled animals instead. Both retrained models were run together with `sleap-nn track` (sleap-nn 0.3.5, default settings, fp32 on the RTX 6000 Ada, 9 November) on the centered instance model's 3,086 validation frames, and scored with sleap-nn's own evaluation:

| | Centered instance alone | Chained, all 3,086 frames | Chained, 318 frames neither model trained on |
|---|---|---|---|
| mOKS / mAP (OKS) | 0.836 / 0.667 | 0.790 / 0.592 | 0.780 / 0.574 |
| Error p50 / p95 / p99 | 1.76 / 11.3 / 30.7 px | 2.14 / 16.9 / 97.6 px | 2.21 / 19.3 / 160.7 px |
| Within 5 px / 10 px | 80.2% / 89.7% | 74.3% / 86.0% | 73.3% / 84.8% |
| Body parts found, of those labeled visible | 95.7% | 95.3% | 94.9% |

- **Chaining costs about 0.05 mOKS, mostly in the worst cases.** The median error grows by 0.4 px, but the 99th percentile triples. That's what a centroid that lands off the animal, or on the wrong one, does to a crop. The chained run gave 6,065 skeletons for 6,163 labelled animals. To improve the pair on new frames, the centroid model is the place to look first.
- **2,768 of these 3,086 frames (90%) were training frames for the centroid model.** sleap-nn 0.3.5 holds out a different random set of frames for each model type, even with the same seed and fraction. That is fixed in the next sleap-nn release (sleap-nn pull request 835). Only 318 frames were held out from both models; on those, the pair scored 0.780. With only 318 frames the 99th percentile there rests on a handful of animals.
- **Read the third column as the pair's accuracy on frames it has never seen,** with the caveat that 318 frames is a small sample.

**Where the centroid model goes wrong.** The centroid model's own predictions (peak threshold 0.2, the ones sleap-nn saves after training) were matched to each labelled animal's anchor point, the Trunk. A prediction within 50 px of it counts as finding that animal; the median labelled animal is about 230 px long.

| Centroid model | Its 3,087 validation frames | Its 27,782 training frames |
|---|---|---|
| Labelled animals missed | 492 of 6,134 (8.0%) | 4,630 of 55,237 (8.4%) |
| Extra detections | 430 | 3,959 |
| Second detection on an animal already found | 246 | 2,255 |
| Detection far from any animal (over 150 px) | 119 | 1,083 |
| Frames with at least one error | 21% | 22% |
| Distance to the anchor when found, p50 / p95 | 7.2 / 27.8 px | 7.2 / 27.4 px |

- **It misses as many animals on the frames it trained on as on new ones,** and its training and validation losses ended about equal (0.00039 and 0.00043). So it isn't memorising its training frames, and more labelled frames of the same kind are unlikely to help much by themselves. That left two things to try:
  - **The model's size.** This one sees each frame at a quarter of its size (scale 0.25), with 16 filters and a maximum stride of 16.
  - **How long it trained.** At 200 steps of 4 frames per epoch, its 197 epochs showed it each training frame only about 6 times. Training stopped once the validation loss had stopped improving by the early-stopping rule. By then the plateau rule had cut the learning rate from 1e-4 to 4e-7, and the check run during training was still creeping up (F1 0.933 at epoch 150, 0.942 at epoch 196). Training longer turned out to be most of it ([below](#training-the-centroid-model-longer)).
- **Misses come with extra detections in about half the cases.** Half of the missed animals had a detection 50–150 px away, and more than half of the extras landed on an animal already found. Of the 492 misses on validation frames, 148 had another animal within 100 px.
- **The cutoffs don't change the picture.** Counting any detection within 100 px as found leaves 7.0% missed. Raising the peak threshold trades misses for extras: at 0.3, 9.9% missed and 245 extras; at 0.5, 16.2% missed and 82 extras. In every case at least 20% of frames keep an error.
- **In 10 recordings it found nothing.** The model detected no animal in 410 of their 413 training frames. These include every frame of two of the three recordings with frames larger than 1024x1280: 1472x1936 (188 frames) and 1536x2048 (90 frames). Both are shrunk to fit 1024x1280 before the model sees them. In the third, at 1464x1936, it found nothing in only 1 of 48 frames. These 10 recordings account for 9% of the misses on training frames. Outside them, 7.7% of animals were missed. Looking at them: two are different arenas (a maze and a large open field), filmed at those larger sizes, where the animal is small once the frame is shrunk. Four are a white round arena, brighter than every one of the other 912 recordings, with a dark animal on a white floor. The other four are the usual bedding cage, but with the animal hard to make out. So these are scenes the model saw very few frames of, not frames it handles badly in general.
- **On the 318 frames neither model trained on, the chained misses and extras are the centroid model's.** The chained run missed 54 animals and made 52 extra detections there, the same counts as the centroid model alone. The centered instance model, given crops centred on the labelled animals, placed every animal's Trunk within 3 px (642 of 642). As a rough check, scoring the 8.4% missed animals as 0 takes the centered instance model's 0.836 (all 3,086 frames) to about 0.77. The chained run scored 0.780 there, so the misses account for about the whole cost of chaining.

#### Training the centroid model longer

**Retraining it with bigger epochs.** Same split, settings and sleap-nn version (0.3.5), on A100 GPUs of a Slurm cluster, 10 November. The main change was `train_steps_per_epoch`, from 200 to 2,000. Each epoch now shows the model 8,000 frames instead of 800, and the same 200-epoch limit allows 10 times as much training. Three runs:

- **Longer, 1 GPU:** only that change.
- **Longer, 2 GPUs:** the same config on two GPUs of one node. sleap-nn splits the steps between them, so an epoch still shows 8,000 frames, 4 on each GPU per step.
- **Bigger, 2 GPUs:** also a bigger model. It sees frames at half size (scale 0.5) instead of a quarter, with 32 filters and a maximum stride of 32 instead of 16 and 16. Sigma 5 at that scale keeps the same 10 px spread in full-size pixels.

That matters because sleap-nn's early-stopping and learning-rate rules count epochs, not frames. "No improvement for 20 epochs" meant only 16,000 frames with 800-frame epochs, so the original run stopped after about 158,000 frames shown in all. It also spent about 45% of each epoch on validation (about 10 s of every 22 s).

Validation F1 from the check run during training (same validation frames), at the same number of frames shown:

| Frames shown | Original, 800 per epoch | Longer, 1 GPU | Longer, 2 GPUs | Bigger, 2 GPUs |
|---|---|---|---|---|
| 80,800–88,000 | 0.916 | 0.916 | 0.883 | 0.950 |
| 157,600–160,000 | 0.942 (where it stopped) | 0.940 | 0.931 | 0.964 |
| 408,000 | — | 0.969 | 0.963 | 0.985 |
| 800,000 | — | 0.979 | 0.978 | 0.994 |
| Best | 0.942 | 0.982 | 0.981 | 0.995 |
| Stopped after | 197 epochs | 163 epochs | 137 epochs | 156 epochs |

All three runs stopped by early stopping, before the 200-epoch limit.

**Where they go wrong.** The same count as for the original model above (anchor within 50 px, peak threshold 0.2), on each run's kept model (`best.ckpt`, the epoch with the lowest validation loss), with predictions made by `sleap-nn predict`:

| On the 3,087 validation frames | Original | Longer, 1 GPU | Longer, 2 GPUs | Bigger, 2 GPUs |
|---|---|---|---|---|
| Labelled animals missed, of 6,134 | 492 (8.0%) | 111 (1.8%) | 113 (1.8%) | 49 (0.8%) |
| Extra detections | 430 | 176 | 210 | 54 |
| Second detection on an animal already found | 246 | 121 | 153 | 48 |
| Detection far from any animal (over 150 px) | 119 | 36 | 37 | 2 |
| Frames with at least one error | 21% | 7.1% | 8.0% | 2.6% |
| Distance to the anchor when found, p50 / p95 | 7.2 / 27.8 px | 5.1 / 18.9 px | 5.5 / 19.5 px | 4.0 / 14.9 px |
| Training frames: animals missed, of 55,237 | 8.4% | 1.4% | 1.7% | 0.7% |
| Training frames: frames with an error | 22% | 5.7% | 6.6% | 2.1% |

- **The 10 recordings where the original found nothing: 9 of them are now fine.** On their 413 training frames, one animal each, the original detected nothing in 410. The longer runs detected nothing in 95 (1 GPU) and 63 (2 GPUs), the bigger model in 94. Almost all of those are one recording, the 1536x2048 one (90 frames): the longer 1-GPU and the bigger model still found nothing in 89 and 90 of its frames, the 2-GPU run in 58. Across the other 9 recordings, at most 6 frames per model had no detection. That recording's frames are shrunk to 62.5% to fit 1024x1280 before the model's own scale, so its animal is the smallest in the package. These are training frames, which flatters every model.
- **Training longer did most of it.** At equal frames shown, the longer 1-GPU run scored about what the original did. The original wasn't learning worse; it stopped too soon. Its learning-rate cuts, from 56,000 frames on, didn't visibly hurt. Misses fell from 8% to under 2% of animals, and frames with any error from about 1 in 5 to about 1 in 14.
- **Doubles are now the main error of the longer runs.** About 70% of their extra detections are a second detection on an animal already found.
- **The bigger model is better on every count.** It missed fewer than half as many animals as the longer small models (0.8% against 1.8%), made about a third of the extra detections, and placed the ones it found closer (4.0 px median). At equal frames shown it was ahead from the start. It costs time live: its network takes 0.9 ms per set of 1 camera and 4.7 ms per set of 4 on an RTX 6000 Ada, against 0.15 and 0.48 ms ([Live speed](#live-speed-of-the-two-centroid-models), below).
- **For a centroid config reused from a small project, check `train_steps_per_epoch`.** Set it so an epoch covers thousands of frames, here 2,000 steps of 4. `campy-train-check` flags the original setting, because validation (772 steps) took more steps than training (200).
- **These are one run of each.** The small differences between the two longer runs, such as 210 extras against 176, may be no more than run-to-run variation.

**Training on two GPUs.** The longer config on two A100 GPUs reached the same score as on one (best F1 0.981 against 0.982, the same 1.8% missed) in 44 minutes instead of 1 hour 39 minutes: 2.2 times as fast, for about the same GPU time (1.5 against 1.65 GPU-hours). Two things in this setup needed working around:

- **sleap-nn picks its main process from `LOCAL_RANK`, which `srun` doesn't set.** Started with `srun`, both GPU processes took themselves for the main one and both wrote the run's label files at startup; one start crashed on that. Setting it from Slurm's own variable fixes it: `srun bash -c 'export LOCAL_RANK=$SLURM_LOCALID; exec sleap-nn train ...'`. Reported upstream as [sleap-nn#842](https://github.com/talmolab/sleap-nn/issues/842), with a fix in [sleap-nn#843](https://github.com/talmolab/sleap-nn/pull/843).
- **`srun` can kill the main process after training.** The second GPU's process exits as soon as training ends, while the main one goes on to predict and score the training and validation frames. This cluster's `srun` ends a job step 5 s after its first process exits, so both 2-GPU runs were killed in that last part. The best model was already saved, so nothing was lost but those final predictions, which were made separately. `srun --wait=0` turns that off.

**Cluster resources, measured.** Every 5 s from the job's own resource counters and `nvidia-smi`, average and peak:

| Run | Asked for | CPU cores busy | Memory used by the programs | GPU busy | GPU memory |
|---|---|---|---|---|---|
| Longer, 1 GPU (1 h 39 min) | 12 cores, 64 GB | 6.7, peak 11.3 | 4.3 GB, peak 17.9 | 47%, peak 78% | 0.9 GB |
| Longer, 2 GPUs (44 min) | 24 cores, 128 GB | 12.3, peak 15.3 | 7.6 GB, peak 8.2 | 48–50% each, peaks 96–100% | 2 GB each |
| Bigger, 2 GPUs (2 h 58 min) | 24 cores, 128 GB | 6.1, peak 6.8 | 12.8 GB, peak 14.0 | 88–91% each | 5 GB each |

- **Memory: 32 GB would have done for every run.** The most any of them used was 18 GB, with the file cache counted too.
- **CPU: about 12 cores for the small model on 1 GPU, 16 on 2 GPUs, 8 for the bigger model.** The small model's GPUs were busy only about half the time, waiting on the workers that read and augment frames, so more cores might speed it up; that wasn't tried. The bigger model kept its GPUs busy with 6 cores.
- **GPU memory is far from the limit.** The most any run used was 5.5 of 40 GB per GPU, so these models would also train on smaller GPUs.

#### Live speed of the two centroid models

`campy-live` (dev `2a60321`, its defaults: TensorRT fp16, fixed crops, CUDA graphs) on the Dell Precision 7875's RTX 6000 Ada, 10 November, in 2D (no calibration). Emulated cameras played clips of 600 validation frames each, all with 2 mice, a different set of frames on each camera, 1024x1280 at 60 fps, recorded with NVENC H.265 on the machine's second GPU. One run of 60 s (3,600 sets) each. Both centroid models were paired with the package's own centered instance model (crop 450, 24 filters, max stride 64, 70.8M parameters), which runs on 512x512 crops, 5 per frame (`--max-instances 5`, the default: the fixed crops cost the same however many animals are found).

| | Sets tracked, of 3,600 | Inference p50 / p99 | Last frame to 2D result, p50 / p99 | Centroid network | Centered instance network |
|---|---|---|---|---|---|
| Small centroid, 1 camera | 3,600 | 3.2 / 3.3 ms | 4.2 / 4.6 ms | 0.15 ms | 2.6 ms |
| Bigger centroid, 1 camera | 3,600 | 4.0 / 4.1 ms | 5.1 / 5.3 ms | 0.91 ms | 2.6 ms |
| Small centroid, 4 cameras | 3,517 | 16.7 / 17.3 ms | 23.3 / 33.8 ms | 0.48 ms | 14.6 ms |
| Bigger centroid, 4 cameras | 2,760 | 21.4 / 22.3 ms | 30.0 / 38.6 ms | 4.7 ms | 15.1 ms |

- **With 1 camera both keep up easily.** The bigger centroid model adds 0.8 ms per set.
- **With 4 cameras neither pair keeps up at 60 fps,** where a set has 16.7 ms. The centered instance model is the reason: its 20 crops of 512x512 take 14.6–15.1 ms by themselves. The bigger centroid model's 4.7 ms then takes a set to 21.4 ms, and 23% of the sets were skipped, against 2% with the small one.
- **To use the bigger centroid model live on several cameras, pair it with a live-sized centered instance model,** such as the 160 px one in [Settings that worked](#settings-that-worked). That pairing wasn't measured. On a slower GPU than the RTX 6000 Ada, every time here grows.
- The network columns are the median per set from a second run of each with campy's stage timer (`bench/live_stage_timing.py`), which waits for the GPU between steps; those runs' total inference came within 0.4 ms of the plain runs' at the median.
- **Precision:** the miss counts above come from sleap-nn in fp32. Live, the networks run as TensorRT fp16 engines, whose keypoints come out a little different; the live runs' detections weren't counted against the labels.
- In the 4-camera runs the GPU spent part of the time at its power limit (its clock was held by the software power cap at 39% of the rig lock's checks over the whole series). The rig lock saw nothing else on the GPUs or the encoder; it marked the series as contaminated only because the machine's security software used 2–3.4 cores of 24 as the test started its processes, as it does on this machine.

### Checking a config before a long run

`campy-train-check` reads sleap-nn training configs and says which settings will cost hours or change what the model sees, before anything starts:

```
campy-train-check centroid.yaml centered_instance.yaml --labels project.pkg.slp
```

It reads the labelled frames' sizes and points, not the images, which took 5 s for the 30,000-frame package above. Each check prints `ok`, `WARN` or `FAIL`:

- **Workers:** no training or validation workers fails. Fewer validation workers than training ones warns, if the images are read as they are (`torch_dataset`).
- **Data pipeline:** "Cache in Memory" warns when the images won't fit, counting one copy per worker on Windows, because sleap-nn would then switch to the JPEG disk cache. A disk cache warns because it's JPEG.
- **Frame size:** empty `max_height` / `max_width` warn when the most common frames would be enlarged. The check gives the size to set.
- **Steps per epoch:** an empty `train_steps_per_epoch` gives the steps a full pass takes, and warns above 5,000. It also warns when validation takes more steps than training.
- **Early stopping:** off, or a `min_delta` under 1e-7, warns. `--like <an earlier run's folder>` suggests 0.5% of that run's best validation loss.
- **Crop:** for a centered instance model, it counts the labelled animals that reach outside the crop, as the GUI's "clipped" warning does. On the package above it found the same 20,524 of 61,371 with the frames enlarged as the GUI did, and 2,142 (3.5%) at their own size.
- **Run folder:** one that already exists fails.

It exits 0 when everything is ok, 1 on a warning and 2 on a failure. On Windows, `tools/windows/train_sleap.ps1 -Config a.yaml, b.yaml` runs the check, asks before starting if it warned, then trains the configs one after another with SLEAP's own Python, without the Run Training dialog.

**Early stopping, replayed.** sleap-nn stops when the validation loss hasn't improved by `min_delta` for `patience` epochs. The configs above had `min_delta: 1e-8`, so any change counted. Replaying other settings on the centered instance retrain's log, the epoch-by-epoch check during training gives:

| `min_delta` / `patience` | Stops after epoch | Training time | mOKS of the model kept |
|---|---|---|---|
| 1e-8 / 20 (as run) | 192 | 15.2 h | 0.841 |
| 1e-7 / 10 | 148 | 11.7 h | 0.841 |
| 3e-7 / 10 | 132 | 10.4 h | 0.840 |
| 1e-6 / 20 | 131 | 10.3 h | 0.838 |
| 3e-6 / 10 | 63 | 4.9 h | 0.790 |

3e-7 is about 0.5% of that model's best validation loss (6.45e-5). The centroid model's loss is about 7 times as large (4.3e-4), so the same number does far less there. Replayed on its log, 0.5% of its loss with patience 10 stopped at epoch 154 instead of 196, with F1 0.939 instead of 0.941. That run took 48 minutes, so there is little to save. These replays come from one run of each model: a different package or model can level off differently.

**12 validation workers instead of 4, measured.** The same centered instance config with `val_data_loader.num_workers: 12` (9 November, 2 short epochs of 2,000 steps on the same machine) validated in 45 and 50 s, against 167 and 175 s with 4 workers. An epoch took 141 s instead of 274–283 s, and its training part 92 s instead of 100–109 s. Validation workers only read and prepare the validation images, so the model and its numbers don't change; the validation loss after each epoch came out within about 1% of the 4-worker run's (0.3% and 1.0%), as GPU training differs slightly from run to run. Together with `min_delta: 3e-7` and patience 10, the retrain above would have taken about 132 epochs of 141 s, about 5.2 hours instead of 15.2. That combination is an estimate from the replay; it wasn't run in full. The test didn't run under the rig lock, though no other job used the machine meanwhile.

## Settings that worked

**Centroid**: 0.25 input scale, 16 filters, max stride 16, **output stride 2**, a 10 px confidence-map spread (sigma, in full-size pixels), anchored on the trunk. Output stride 2 with sigma 10 found 97.6% of the mice in the validation frames, against 94.8% at output stride 4 with sigma 20. Most of the remaining misses were mice touching each other.

On the 30,000-frame package above, the same centroid size reached F1 0.98 with 2,000 steps per epoch, and a bigger one (scale 0.5, 32 filters, max stride 32) 0.995, at 0.9 ms per set of 1 camera and 4.7 ms per set of 4 on an RTX 6000 Ada ([Training the centroid model longer](#training-the-centroid-model-longer)).

**Centered-instance**: a 320 px crop scaled to half size, so the model sees **160 px**, with **24 filters**, **max stride 32** and sigma 5 px.

- *Crop size* comes from the animals. Measured on 3,000 labelled mice, a trunk-centred crop needed 286 px for 99% of them and 369 px for the largest (rearing, seen from the side). A 320 px crop holds all but 10 of the 3,000.
- *Scale the crop down* rather than cropping smaller. Half scale was as accurate as 0.6–0.8 scale with max stride 32.
- *Max stride 32*, not 16. With max stride 16, at inputs of 256 px and up, the model sees too little of the crop to tell which mouse is the centred one, and puts the whole skeleton on a neighbour more often. Across all the crop sizes tried, max stride 32 cut wrong-mouse skeletons from about 11 to 4 per 293.
- *24 filters* beat 16. A filter rate above 2.0 helped the small models catch up, but didn't improve this one.

Accuracy on the same 293 validation mice (11 body parts, median / 90th / 99th percentile error in pixels, and how many skeletons landed on the wrong mouse):

| Centered-instance model | Error p50 / p90 / p99 | Wrong mouse |
|---|---|---|
| 160 px (320 px at half scale), 24 filters, max stride 32 | 3.5 / 12.7 / 51.4 px | 2 |
| 320 px at full scale, 24 filters, max stride 32 | 3.1 / 11.4 / 52.6 px | 4 |
| 192 px (384 px at half scale), 24 filters, max stride 16 | 3.9 / 13.4 / 66.5 px | 7 |
| 192 px (384 px at half scale), 16 filters, max stride 16 | 4.3 / 16.1 / 80.6 px | 8 |
| Standard SLEAP 1.x model, for reference (its own validation split) | 3.7 / 12.9 / 56.9 px | 3 |

## Choosing one that keeps up

1. **Benchmark the sizes first**, untrained, on the machine that will run them. Run time doesn't depend on the weights:
   ```
   python bench/sleap_infer_bench.py --precision fp16 --crops-per-frame 5 \
       --centroid-output-stride 2 --crop 160 --instance-filters 24 --instance-max-stride 32 \
       --fixed-crops --cuda-graphs --engine auto --cpus auto --pace 60 --hold-clock on
   ```
   `--crop` is the size the centered-instance model sees, `--crops-per-frame` is the number of animals, and `--frames` is the number of cameras (3 by default). `--sweep` runs a preset grid of 32 sizes. `--fixed-crops --cuda-graphs --engine auto --cpus auto` times each set with `campy-live`'s own code, as it runs by default: a fixed number of crops, one CUDA graph per set, the networks compiled (TensorRT on NVIDIA, `torch.compile` on ROCm), on the CPUs `campy-live` picks. It needs campy installed (or its folder on `PYTHONPATH`); the first row of each size and camera count builds its engines (10–40 s, timed only as the row's first call) and keeps them for the next run. Once you have trained models, `--trained CENTROID INSTANCE` times them the same way. Without `--fixed-crops`, the script times sleap-nn's own top-down layer in plain PyTorch, as the older numbers here were.
   `--pace 60` starts the sets 60 times a second, as the cameras deliver them, and `--hold-clock on` keeps the GPU's clock up as `campy-live` does. Without them the numbers mislead: a GPU lowers its clock between paced sets, and a heavier model, which keeps it busier, can then look as fast as a light one. Each row records the clock the GPU ran at.
2. **Leave about 2.5 ms.** With `--fixed-crops --engine auto`, the benchmark's time per set matched `campy-live`'s live within 0.2 ms with the trained 5-mouse models (28 October). Live, the 2D results then come 0.6–1.2 ms later on Linux and 1.1–2.5 ms later on Windows (noticing the set, the copy out of shared memory), and the 3D 1–1.5 ms after that. At 60 fps, pick a model whose benchmark p99 stays under about 14 ms. At 30 fps there is far more room. (Timing sleap-nn's own layer, without `--fixed-crops`, the live pipeline ran 1–1.7 ms slower at the median and 2–2.5 ms at p99.)
3. **Check it live**: the summary's skipped sets should be zero ([Live tracking](live-tracking.md)).

With compiled models, as `campy-live` runs them by default, the trained 5-mouse pair (the 160 px model below) took 5.3–5.5 ms per set on 3 cameras (p99 5.4–5.7) on both the EVO-X2 and the Pro Max Slim's RTX 2000 Ada, and 14.1–15.8 ms on 8 cameras, just under the 16.7 ms of 60 fps; on the Precision 7875's RTX 6000 Ada, 1.6 and 3.2 ms (28 October; [hardware guide](hardware.md)). Before compiled models, timing sleap-nn's own layer in plain PyTorch: on the EVO-X2 with 5 mice and 3 cameras, the benchmark p99s were 14.0 ms for the 160 px model, 15.3 ms for the 24-filter 192 px model and 10.6 ms for the 16-filter one. In the full live pipeline the 160 px model skipped nothing. The 24-filter 192 px model, with less room, still skipped a set now and then, and the 16-filter one kept up easily but was less accurate. On the Pro Max Slim (RTX 2000 Ada) the 160 px model took 16.5 ms per set with 5 mice, which is too close to the 16.7 ms between frames: it skipped 4–6% of the sets. Use the 16-filter 192 px model there, or 30 fps. The [hardware guide](hardware.md) has the live measurements.

## Lighter models for 8 cameras on an RTX A2000 (2 mice, 7–9 November 2026)

**In short:** the Dell Pro Tower Plus films one box with 8 cameras at 60 fps, 2 mice at a time. With the pair it had (160 px centered-instance model), its RTX A2000 took 14.7 ms at p99 from a frame to its 2D poses: over the 13.3 ms aimed for, though it skipped no set. Keeping that pair's settings, the centroid model was fine-tuned on pseudo-labels from a larger teacher model, and the centered-instance model was shrunk to a 128 px input and fine-tuned the same way. That pair takes 12.3 ms at p99 on the A2000 and tracks every set. (That is with 2 crops a camera and counted to the 2D poses. Re-timed on 14 December with the third crop campy gives since 2.10.0, and counted to the 3D poses, no pair met 13.3 ms: [Live tracking](live-tracking.md#re-timed-with-3-crops-against-the-3d-poses-14-december-2026).) On a session none of the models trained on, it misses one mouse fewer, puts fewer skeletons on the wrong mouse, and places body parts a little closer than the round-1 pair of the same size. Making a model smaller costs less accuracy than training it on a session it hasn't seen.

**The budget.** At 60 fps a set of 8 frames comes every 16.7 ms. The aim was 2D poses within 13.3 ms (80% of that) at p99, measured live with `campy-live`'s defaults (fixed crops, CUDA graphs, TensorRT fp16, the GPU clock held).

**How every model was trained and scored:**
- **Data.** Every model trained on the same frames:
  - the 30,869-frame top-view package above;
  - 4 of the box's 5 labelled sessions: 720 frames to train on and 80 to check training against.
  
  All runs used the same split, seed and augmentation. The settings are 12 body parts, centroid anchored on the trunk, as in [Settings that worked](#settings-that-worked) unless a table says otherwise.
- **Held-out session.** The fifth session was held out to score the models: 2 mice filmed by all 8 cameras, 200 labelled frames (25 per camera), 400 mice.
- **Scoring.** The scores below run each pair through `campy-live`'s own code (fixed crops, TensorRT fp16) on a cluster GPU, with 2 animals per frame:
  - *Missed*: a labelled mouse with no skeleton.
  - *Extra*: a skeleton with no mouse under it.
  - *Wrong mouse*: a skeleton on the other mouse.
  - *Error*: the distance between each predicted body part and its label, in full-size pixels.
- **The previous pair can't be scored here.** The pair the Tower Plus had was trained on all 5 sessions, including the held-out one. On those frames it scores 2.0 px at the median, from memory, not skill. Round 1's 320 → 160 px pair has its settings and was trained without that session; it is the baseline.

**Round 1: smaller sizes (7 November).** The sizes were timed untrained on the A2000 (`bench/sleap_infer_bench.py`, 8 frames, 2 mice, p99 of a set), then trained and scored on the held-out session:

| Centroid | Centered instance | Benchmark p99 | Missed / extra / wrong mouse of 400 | Error p50 / p99 |
|---|---|---|---|---|
| scale 0.25, 16 filters, output stride 2 | 320 → 160 px, 24 filters | 11.1 ms | 7 / 2 / 29 | 6.12 / 82.6 px |
| same | 320 → 128 px, 24 filters | 8.7 ms | 7 / 2 / 26 | 6.37 / 79.9 px |
| same | 320 → 160 px, 16 filters | 8.2 ms | 7 / 2 / 27 | 6.68 / 80.4 px |
| same | 320 → 128 px, 16 filters | 6.9 ms | 7 / 2 / 29 | 6.95 / 84.2 px |
| scale 0.1875 | 320 → 160 px, 24 filters | 9.4 ms | 12 / 6 / 23 | 6.17 / 76.0 px |
| output stride 4 | 320 → 160 px, 24 filters | 9.7 ms | 18 / 3 / 18 | 6.13 / 71.5 px |
| scale 0.1875, output stride 4 | 320 → 128 px, 16 filters | 4.7 ms | 26 / 3 / 23 | 7.19 / 75.6 px |

- **A smaller centered-instance model costs little.** Going from 160 to 128 px moved the median error by 0.25 px.
- **A smaller centroid model loses mice.** Each smaller centroid missed 12 to 26 mice instead of 7. A missed centroid is a whole missing skeleton, so the centroid stayed at scale 0.25, output stride 2.
- **New sessions are the larger gap.** On frames from the training sessions the same 320 → 160 px pair is within 3.5 px at the median. On the held-out session it is 6.1 px.

**Round 2: fine-tuning on the box's labels alone did nothing.** Each round-1 model was trained further (learning rate 2e-5, 40 epochs of 500 steps):
- on the box's 720 frames alone;
- or on those frames mixed with 2,160 top-view frames.

Every score stayed within 0.15 px of round 1. 720 frames from 4 sessions are too few to teach more.

**Round 3: bigger crops didn't help either.** In the training labels the nose reaches up to 182 px from the trunk, past the 160 px half-width of a 320 px crop. So 384 and 448 px crops were tried, shrunk to 128–224 px, with 24 and 16 filters (12 models, each with the round-1 centroid). None was more accurate than 320 → 160 px at the same speed:
- At the same model input size, a bigger crop is shrunk more, so the model sees less detail. For example, 384 → 128 scored 6.55 px against 6.37 for 320 → 128.
- Body parts that far out are rare: 0.05% of training labels are 150 px or more from the trunk.
- The larger inputs were too slow. 384 → 192 and 448 → 224 with 24 filters skipped sets live.

**Crops shrunk by an uneven factor lose nothing for it.** 320 → 128 is a 2.5 times shrink, not a whole number. Both sleap-nn's training and `campy-live` shrink crops with torchvision's bilinear resize with antialiasing on, which smooths before it samples, so an uneven factor doesn't alias fine detail. The error grew steadily with the shrink factor. For example, 384 px crops shrunk to 192, 160 and 128 px (2, 2.4 and 3 times) scored 5.93, 6.32 and 6.55 px.

**Round 4: pseudo-labels from a larger model (9 November).** A larger top-down pair served as the teacher. Its backbone is DINOv2, and it was fine-tuned on the box's labels. On the held-out session it was within 3.9 px at the median, against 6.1, but too slow to run live. Pseudo-labels were made like this:
1. The teacher ran on 4 unlabelled recordings of the box. Three had 2 mice and one had 4.
2. Only frames where the 8 cameras' poses agreed in 3D were kept.
3. From each camera of each session, 100 frames were picked: half where the round-1 pair disagreed with the teacher, half spread through the session.

That gave 3,100 pseudo-labelled frames. Two ways of using them were tried:
- **Fine-tuned:** each round-1 model was trained further on the box's labels, 2,160 top-view frames and the pseudo-labels (learning rate 2e-5, 40 epochs of 500 steps).
- **From scratch:** the round-1 recipe was rerun with the pseudo-labels added to its training data.

| Pair (each fine-tuned unless marked) | Missed / extra / wrong mouse of 400 | Error p50 / p90 / p99 | Within 5 px |
|---|---|---|---|
| Round 1, 320 → 128 px, 24 filters (baseline) | 7 / 2 / 26 | 6.37 / 28.6 / 79.9 px | 40.8% |
| **Centroid without the 4-mouse session + 320 → 128 px, 24 filters** | **6 / 2 / 22** | **6.00 / 27.1 / 77.9 px** | 43.1% |
| Centroid without the 4-mouse session + 320 → 128 px, 16 filters | 6 / 2 / 22 | 6.42 / 29.1 / 80.5 px | 41.1% |
| Centroid without the 4-mouse session + 320 → 160 px, 24 filters (too slow) | 6 / 2 / 16 | 5.58 / 25.6 / 71.2 px | 46.2% |
| Centroid with all 4 sessions + 320 → 128 px, 24 filters | 9 / 6 / 18 | 5.89 / 26.1 / 75.1 px | 44.0% |
| From scratch, both models, 320 → 128 px, 24 filters | 8 / 6 / 27 | 5.90 / 28.0 / 84.2 px | 43.4% |
| From scratch without the 4-mouse session, both models, 320 → 128 px, 24 filters | 12 / 5 / 18 | 5.80 / 26.5 / 72.9 px | 44.1% |
| Round 1, 320 → 128 px, 16 filters (for the 16-filter row) | 7 / 2 / 29 | 6.95 / 32.0 / 84.2 px | 37.2% |

- **Pseudo-labels help where more of the same labels didn't.** The fine-tuned pairs place body parts closer and put fewer skeletons on the wrong mouse. Most of the wrong-mouse gain comes from the centroid model: a better centre gives a better crop.
- **Leaving out the 4-mouse session helped the fine-tuned centroid model.** With it, the fine-tuned centroid model missed 9 mice and added 6 extra skeletons. Without it, it missed 6 and added 2 (round 1: 7 and 2). Each was trained once, and retrained from scratch, leaving the session out didn't help: it missed 12 mice instead of 8 and added 5 instead of 6. The centered-instance models above were fine-tuned with all 4 sessions; only the centroid model leaves it out.
- **Fine-tune; don't retrain from scratch.** Retrained from scratch with the pseudo-labels, the centroid model missed 8–12 mice.
- **What runs on the Tower Plus now:**
  - The centroid fine-tuned without the 4-mouse session, with the fine-tuned 320 → 128 px, 24-filter model.
  - The 16-filter model as the faster spare. It is about as accurate as round 1's 160 px pair and leaves 2.6 ms of headroom (2D poses, 2 crops a camera).
  - Since 14 December the box's tracked configs use a distilled version of the 16-filter model (pull request 400) with the same centroid: re-timed with 3 crops, it was the fastest pair ([Live tracking](live-tracking.md#re-timed-with-3-crops-against-the-3d-poses-14-december-2026)).

  Live timings for both are in [Live tracking](live-tracking.md#lighter-models-for-2-mice-november-2026).

**Precision.** The scores ran TensorRT fp16 on a cluster GPU, and live runs TensorRT fp16 on the A2000. Two GPUs in fp16 don't give bit-identical keypoints. Live against offline was checked on the earlier pair (7 November, 8 cameras, 57,600 camera frames): body parts within 0.03 px at the median and 94.5% within 0.5 px. In 2.4% of mice the two GPUs picked a different centroid peak, and those skeletons differed more. That check wasn't repeated for the new pairs. Each model was trained once, so a difference of one or two mice, or under about 0.2 px, may be run-to-run noise.

### Round 5: the larger model as a teacher (11 November)

**In short:** the larger model from round 4 (DINOv2 backbone, too slow to run live) taught the light centered-instance model in two ways. First, it labelled 9 times more frames than in round 4: 26,889 frames from 14 recordings of the box (2-mouse ones, and also 1-, 3- and 5-mouse ones, which a centered-instance model can learn from too). Second, the light model also learned to copy its confidence maps. With both, the 16-filter spare now beats the 24-filter model the Tower Plus runs: fewer skeletons on the wrong mouse, body parts closer in 2D and in 3D, at 10.7 ms instead of 12.3 ms at p99. The 24-filter model trained the same way is better again: it closes half of the gap to the teacher in 2D and four fifths of it in 3D. Only the centered-instance model changes. The centroid model stays as it is: none of the larger models finds the mice better.

**What "teacher" means here.** A large model is accurate but too slow for 8 cameras at 60 fps. A light model is fast but has seen few labelled frames. The large model can teach the light one in two ways:
- **Pseudo-labels** (round 4's method, now at a larger scale). The teacher runs on recordings nobody labelled. Frames where the 8 cameras' poses agree in 3D become training labels. The 3D also corrects one camera's mistake from the others.
- **Confidence maps** ("soft targets"). On every training step the teacher looks at the same crop as the light model. The light model is trained to match the teacher's map for each body part, as well as the label's. A map says more than a label: where the teacher is unsure, and which other places it considered.

**The gap to close.** On the held-out session (the same 400 mice as above), each model was scored in 2D as above. It was also scored in 3D, which the earlier rounds didn't do. That session has 25 moments labelled in all 8 cameras. For each, both the predictions and the hand labels were triangulated with `campy-live`'s own 3D code (`bench/model_eval_3d.py`) and compared. The 3D error is in millimetres.

| Centered-instance model (centroid: the one on the Tower Plus) | Wrong mouse of 400 | Error p50 | Within 5 px | 3D error p50 | 3D within 5 mm | Frame to 2D, p99 on the A2000 |
|---|---|---|---|---|---|---|
| Teacher: DINOv2, 450 px crops at full size | 14 | 3.97 px | 54.0% | 4.19 mm | 58.6% | too slow |
| 320 → 128 px, 24 filters, round 4 (on the Tower Plus now) | 23 | 5.97 px | 42.4% | 5.35 mm | 47.2% | 12.3 ms |
| 320 → 128 px, 16 filters, round 4 (the spare) | 21 | 6.43 px | 40.3% | 5.97 mm | 42.3% | 10.7 ms |
| 24 filters, the larger pseudo-label set | 20 | 5.33 px | 46.6% | 4.83 mm | 50.8% | 12.3 ms |
| 16 filters, the larger pseudo-label set | 15 | 5.72 px | 44.0% | 5.27 mm | 48.2% | 10.7 ms |
| **24 filters, pseudo-labels + the teacher's maps** | **14** | **4.90 px** | **49.6%** | **4.43 mm** | **54.2%** | 12.3 ms |
| **16 filters, pseudo-labels + the teacher's maps** | **17** | **5.34 px** | **46.4%** | **5.21 mm** | **48.8%** | **10.7 ms** |

- **How to read it.** All rows use the same centroid model, so they miss the same 6 mice of 400 and add the same 2 extra skeletons. "Within 5 px" counts a body part the model leaves out (its peak is under `campy-live`'s 0.2 threshold) as a miss. The teacher leaves out 8% of body parts, more than any light model, which flatters its median.
- **Four runs of each of the last two rows.** Each size was trained three times for up to 40 epochs with different random seeds, and once for up to 80 epochs. The rows show the run with the lowest validation loss on the box's 80 validation frames, not the best scores here; for both sizes that was the 80-epoch run. The other runs:
  - 24 filters, 40 epochs: 14, 26 and 14 wrong; 4.90, 5.44 and 4.99 px; 3D 4.60, 4.88 and 4.56 mm. The second run stopped after 11 epochs: its validation loss stopped improving for 8 epochs early on. It is the worst of the four.
  - 16 filters, 40 epochs: 17, 17 and 20 wrong; 5.42, 5.29 and 5.38 px; 3D 4.91, 4.99 and 5.11 mm.

  Every run of either size beats the 24-filter model now on the Tower Plus on every measure but one: one 24-filter run put 26 skeletons on the wrong mouse, against 23. The 3D numbers come from 25 moments (600 body parts), so differences of 0.2–0.3 mm between runs are within this spread.
- **The speeds are those of the round-4 models.** Training changes the weights, not the shape, and a model's speed depends only on its shape. So the last column is the live replays of round 4 on the A2000 ([Live tracking](live-tracking.md#lighter-models-for-2-mice-november-2026)). These models weren't timed again.

**What each step bought** (24 filters; the median of the three 40-epoch runs where there are three):
1. **More pseudo-labels** gave most of it. Round 4 had 3,100 pseudo-labelled frames from 4 recordings, 100 frames per camera. This round has 26,889 from 14 recordings, up to 300 per camera. Half are frames where the old light pair disagreed with the teacher; half are spread over the recording.
   - Error: 5.97 → 5.33 px.
   - 3D: 5.35 → 4.83 mm.
   - Wrong mouse: 23 → 20.
2. **The teacher's maps** added a little more on the same frames: 5.33 → 4.99 px, 4.83 → 4.60 mm. On round 4's 3,100 frames they gave about the same: 5.98 → 5.65 px and 5.27 → 5.13 mm, each the mean of three runs.
3. **A higher learning rate.** These models were fine-tuned at 5e-5 (round 4: 2e-5, 40 epochs of 500 steps). With the pseudo-labels of the first 7 recordings, 5e-5 did slightly better: 5.35 → 5.23 px, 4.81 → 4.76 mm, wrong mouse 17 → 15.
4. **Longer training.** With 80 epochs instead of 40 (and stopping only after 15 epochs without progress, instead of 8), the validation loss went lower for both sizes. On the test session, same seed: 24 filters 3D 4.60 → 4.43 mm, 2D unchanged at 4.90 px; 16 filters 2D 5.42 → 5.34 px, 3D 4.91 → 5.21 mm, within the spread of its runs. Each took about 25 minutes.

**What didn't help:**
- **Copying the teacher's maps as they are.** The teacher's peaks are lower than a label's (about 0.6–0.7 against 1). A model trained to copy them left 2.5 to 8 times more body parts under the 0.2 threshold. So a body part whose teacher peak is at least 0.3 is scaled up to a peak of 1, and only unsure ones keep the teacher's low peak (`--peak-floor`, below).
- **The teacher's maps alone**, without the labels: worse than half and half.
- **A smaller input.** 320 → 96 px with 16 filters, trained the same way on the first 7 recordings, did no better in 2D than the 16-filter 128 px spare before this round (6.39 against 6.43 px) and worse in 3D (6.23 against 5.97 mm).
- **The centroid model on the new pseudo-labels.** Fine-tuned on 4 of the new 2-mouse recordings, it missed 9 mice instead of 6. The teacher pair's own centroid model misses 13, so there was no better centroid to learn from.
- **Training from scratch** with the teacher, on the first 7 recordings: after 15 epochs (about 45 minutes) its validation loss was still 50% above the fine-tuned models'. It would have needed about 10 GPU-hours, and round 4 found fine-tuning better on this box, so it was stopped.

**The number of mice per recording came from the teacher**, as the count it found in the most camera frames (91–99% of them in each recording), not from the recordings' names. Two recordings hold a different number than their names say.

**Recommendation:** replace the Tower Plus's centered-instance model with one of these two, and keep its centroid model:
- **16 filters**, to keep 2.6 ms of headroom. It is more accurate than the model running now on every measure, though by little in 3D (5.21 against 5.35 mm).
- **24 filters**, for the most accuracy, at the same speed as now: 9 fewer skeletons on the wrong mouse, and 3D within 4.43 mm at the median against 5.35.

Both are on the Tower Plus since 11 November, in its panel's Live models box beside the round-4 pairs. Its daily live config still starts on the round-4 24-filter pair until someone picks another.

**Precision.** These scores ran in PyTorch fp16, without compiled engines, on a cluster GPU: the teacher has no TensorRT engine, so every model ran the same way. The model on the Tower Plus scores 5.97 px here, against 6.00 px with TensorRT fp16 in round 4. The teacher also ran in fp16 under autocast during training. Its maps differ from fp32 maps by fp16 rounding, which is far smaller than their spot widths.

#### Training with a teacher

The models above were trained with our own code around sleap-nn's trainer. The same method is proposed to sleap-nn itself as a config option, `trainer_config.distillation` ([talmolab/sleap-nn#923](https://github.com/talmolab/sleap-nn/pull/923), not merged yet). Once a sleap-nn release has it, a student is trained with an ordinary `sleap-nn train` and this in its config:

```yaml
trainer_config:
  distillation:
    teacher_model_path: runs/big_instance   # a trained centered-instance model
    alpha: 0.5        # half the loss from the teacher's maps, half from the labels
    peak_floor: 0.3   # body parts the teacher is sure of are scaled to a peak of 1
```

- **What it does.** On every training step the teacher sees the same augmented crop as the student, cut to its own size around the same centre. Its maps are blurred to the student's spot size and sampled at the student's output pixels.
- **Validation is unchanged.** Validation, and so `best.ckpt`, uses the labels only. The teacher isn't saved in the student's checkpoint, so the student runs at its own speed.
- **The teacher's maps can come from any backbone sleap-nn can load.** It may have more body parts than the student; they are matched by name.
- **Training time.** The teacher runs on every training batch. With sleap-nn#923's code, an epoch of 500 steps of the 128 px, 16-filter model took 19.8 s with the DINOv2 teacher and 11.4 s without, on one A100 (1 December).

## Where a set's time goes

`bench/live_stage_timing.py run` runs `campy-live` itself with a timer around each stage of each set. Before and after each stage it waits for the GPU to finish, so each stage counts only its own work. Its docstring lists the stages. `bench/live_stage_timing.py kernels` profiles the two models layer by layer: GPU time per layer, against the bytes each layer moves and the arithmetic it does.

On the EVO-X2, with the settings above, 3 cameras replaying 5 mice at 60 fps (3,592 sets, 15 crops in most). Times are per set, in ms:

| Stage | p50 | p99 |
|---|---|---|
| Copy the set out of shared memory | 0.64 | 1.31 |
| Upload to the GPU | 0.21 | 0.67 |
| Centroid preprocessing (shrink 1024×1280 to 256×320) | 0.53 | 1.05 |
| **Centroid model** | **2.14** | 2.94 |
| Centroid peak finding (the CPU waits for the GPU here) | 1.03 | 1.58 |
| Cutting out the crops | 0.75 | 0.84 |
| Crop preprocessing (320 to 160 px), uint8 to float for both models | 0.25 | 0.44 |
| **Centered-instance model** | **9.11** | 9.33 |
| Instance peak finding | 0.77 | 1.57 |
| sleap-nn's other steps between and after the models | 0.64 | 1.07 |
| Results back to the CPU (4 downloads) | 0.12 | 0.33 |
| **Upload to results back, timed per stage** | **15.7** | **17.5** |
| The same, untimed (as `campy-live` logs it) | 15.3 | 17.7 |
| The same, untimed, `--cuda-graphs` | 15.1 | 16.7 |
| 3D (on its own thread, alongside the next set) | 1.2 | 2.4 |

- **The models are 72% of the time, and the centered-instance model alone is 58%.** Moving data in and out (copy, upload, downloads) is about 1 ms. Making those steps faster can save a few tenths of a millisecond at most.
- **The steps hardly overlap.** Timed one at a time, the stages add up to almost the same time as the untimed run (15.7 against 15.3 ms).
- **CUDA graphs save about 0.2 ms here.** The GPU is busy computing, not waiting for work to be sent to it.
- **Memory bandwidth isn't the limit, even on the high-resolution layers.** The GPU copies 213 GB/s in this test. The largest layers (the first convolutions, at 160×160 and 256×320) reached 66–172 GB/s, and most convolutions run at 12–39 TFLOP/s, close to the GPU's 34 TFLOP/s fp16 matrix speed. Activations this size mostly stay in the chip's cache.
- **The biggest waste is the upsampling.** The models' bilinear upsampling layers took 3.7 ms of GPU time per set, a third of both models, and the casts between fp16 and fp32 around them took another 1.5 ms. Under fp16 autocast, PyTorch runs bilinear upsampling in fp32, with a kernel that handles each output pixel in a single thread and loops over all the crops and channels. On the smallest layers (5×5 and 10×10 pixels, 384–768 channels) that leaves the GPU almost idle: 1.45 and 0.98 ms, at 2–6 GB/s. Run in channels-last layout, those two layers gave identical keypoints, and the whole top-down step went from 13.8 to 12.4–12.6 ms per set. In the larger layers channels-last was slower, so it helps only the small ones. `campy-live --fast-upsample` does this by itself (on by default on AMD GPUs when the networks run in plain PyTorch, see [Faster upsampling](live-tracking.md#faster-upsampling-on-amd---fast-upsample-on-by-default-with-rocm-when-no-engine-runs)): while it warms up it times every upsampling layer both ways, for every number of crops, and keeps the faster. On the EVO-X2 that moves the 5×5, 10×10 and most 20×20 layers to channels-last (5×5×768 with 15 crops: 1.45 to 0.08 ms) and leaves the rest. In the live replay with `--fixed-crops --cuda-graphs`, a set went from 13.6 to 10.6 ms.
- **Shrinking the frames converts them to float first.** On the GPU, torchvision turns all three 1024×1280 frames from uint8 into float32, shrinks them with antialiasing, and rounds them back to uint8. The model then divides by 255 at 256×320. That costs 0.5 ms per set.

The table above is sleap-nn's own top-down layer, run in plain PyTorch: `campy-live`'s default before pull requests 126–147.

### With today's defaults (fixed crops, one CUDA graph, compiled networks)

`campy-live`'s defaults now run the whole set as one CUDA graph (`--fixed-crops`, `--cuda-graphs`), with the two networks compiled (`--engine auto`: `torch.compile` on the EVO-X2, TensorRT on NVIDIA). A graph can't be stopped halfway to time one step, so `bench/live_stage_timing.py run --timing stages` (its default) records each step of the same code as a graph of its own, in the same order and the same GPU memory, and waits for each in turn. Every 100th set it also runs `campy-live`'s own single graph on the same frames: the two outputs were identical in every check. Waiting between steps costs 0.1–0.3 ms per set, so the steps add up to a little more than `campy-live`'s own untimed time (last rows).

Measured on 22 October 2026, campy dev after pull request 148, the same 5-mouse replay (3 cameras, 60 fps, 3D), 2 runs of about 3,560 timed sets on each machine, every run `RIG_CLEAN`. Per set, p50 / p99, in ms; the GPU's own time for each step was within 0.03 ms of these:

| Step | EVO-X2 (Radeon 8060S, `torch.compile`) | Pro Max Slim (RTX 2000 Ada, TensorRT) | Precision 7875 (RTX 6000 Ada, TensorRT) |
|---|---|---|---|
| Copy the set out of shared memory (before the timer `campy-live` logs) | 0.17 / 0.33 | 0.28 / 0.46 | 0.23 / 0.86–1.06 |
| Upload to the GPU, into the graph's input | 0.14 / 0.20 | 0.37 / 0.52 | 0.22 / 0.69–0.72 |
| Shrink the frames to 256×320 | 0.17 / 0.20 | 0.20 / 0.25–0.28 | 0.06 / 0.24–0.36 |
| **Centroid network** (with the / 255) | **0.95** / 0.99–1.01 | **0.84** / 0.93–0.94 | **0.22** / 0.84 |
| Centroid peaks, top 5 per frame, refinement | 0.31 / 0.36–0.38 | 0.18 / 0.23 | 0.17 / 0.38–0.39 |
| **Cutting out the 15 crops** | **0.66–0.67** / 0.77 | **0.47** / 0.51–0.52 | 0.09 / 0.39 |
| Shrink the crops to 160×160 | 0.12 / 0.15 | 0.09 / 0.12 | 0.04 / 0.16–0.19 |
| **Centered-instance network** | **3.39–3.41** / 3.48–3.49 | **3.52–3.53** / 3.78–3.83 | **0.78** / 2.90–2.91 |
| Instance peaks, refinement, packing the results | 0.30 / 0.33 | 0.18 / 0.21 | 0.12 / 0.33 |
| Results back to the CPU (one copy, one wait) | 0.10 / 0.29–0.31 | 0.13 / 0.23 | 0.12–0.13 / 0.23–0.24 |
| Upload to results back, timed step by step | 6.20 / 6.58–6.63 | 6.02–6.03 / 6.52–6.57 | 1.92 / 6.19–6.20 |
| The same, untimed (as `campy-live` logs it) | 5.93–5.94 / 6.10–6.12 | 5.80–5.82 / 6.54–6.55 | 1.62–1.63 / 3.63–5.10 |
| **The same, with the faster crop below** (pull request 151) | **5.46–5.47 / 5.64** | **5.49–5.54 / 6.46–6.50** | 1.62 / 4.40–5.24 |
| **The same, with the clock-hold fixes below** (pull request 152) | **5.46–5.48 / 5.60–5.64** | **5.49 / 5.63–5.65** | **1.60–1.61 / 1.71–1.72** |

- **The networks are now 70–75% of a set.** Moving data in and out (the copy out of shared memory, the upload and the download) is 0.4–0.8 ms, and the shrinking 0.1–0.3 ms. Even made free, they would save little.
- **Cutting out the crops was the largest step outside the networks**: 0.67 ms on the EVO-X2 and 0.47 ms on the Pro Max Slim, though it only copies 1.5 MB. It followed sleap-nn's way: pad all three frames with 320 pixels of zeros on every side (writing 9.6 MB), then index them by frame, row and column, with three indexes for every pixel. PyTorch's indexing kernel is slow with three indexes, on ROCm and on the RTX 2000 Ada alike (on the RTX 6000 Ada it took 0.07 ms). Since pull request 151, `campy-live` computes one number per pixel (where it is in the unpadded frames) and reads the frames with a single gather, writing 0 where a crop runs past a frame's edge, as the padding did. The pixels are exactly the same: in a test of 400 random sets, half with crops past the edges, and in the replays, where every keypoint of every set was identical to the bit. The crop took 0.69 → 0.18 ms on the EVO-X2, 0.44 → 0.12 ms on the RTX 2000 Ada and 0.07 → 0.06 ms on the RTX 6000 Ada, measured alone in a CUDA graph; the whole set's graph also holds 25 MB less GPU memory (126 → 101 MB on the EVO-X2, 59 → 42 MB on NVIDIA). Compiled with `torch.compile`, the same crop would take 0.02 ms, another 0.1–0.2 ms, but on NVIDIA that would add Triton next to TensorRT.
- **The RTX 6000 Ada's p99 is its GPU clock, not data.** All of that machine's slow sets came in one or two stretches of about 1.3 s per minute (12–13.4 s and around 36 s into the replay), in which every step, network or copy, ran 3–4 times slower on the GPU itself. Those are the moments when `--hold-gpu-clock-blocks auto` tries spinning one block fewer: after 10 s at full clock it drops from 1 block to none, the RTX 6000 Ada's clock falls to 800–975 MHz within half a second, and 1 s later `auto` puts the block back and waits twice as long (20 s, 40 s, … up to 320 s) before trying again. In each 60-s replay it did that twice (4 block changes); in the 10-s stretches without a try, p99 was 1.7–2.0 ms. In a long recording the tries become rare (one 1.3-s stretch every 5 minutes or so), so a long recording's p99 would be close to 2 ms. The Pro Max Slim tries too, but its clock only falls to about 2,050 MHz. Since pull request 152, `auto` doesn't try a count of blocks again on a GPU once it turned out too few there (below).
- **The EVO-X2's first-second hiccup is one set.** The first set after the recording starts takes 25–57 ms (the next one is then skipped); every other set of the first second is normal. In that set the upload waits about 27 ms on the CPU for a copy the GPU does in 0.05 ms. With `--hold-gpu-clock off` it went away (the slowest set 12 ms, nothing skipped), but every set was 0.8 ms slower (6.7 ms), so the cause is the clock hold's spinners starting just before the first set (`GpuClock.Start` runs once the feed is there). The cause turned out to be the spinners' length, not their start (below); fixed in pull request 152.
#### The clock hold's two timing problems, fixed (pull request 152)

Measured on 23 October 2026 on the same replay (5 mice, 3 cameras, 60 fps, 3D), on campy dev with pull request 151 ("before") and the same with pull request 152 ("after"), each under the rig lock, 4–6 runs per machine of about 3,590 sets, every run `RIG_CLEAN` (one batch on the Pro Max Slim was not, because a Windows shadow-copy service used 2.7 cores for a few seconds; it was rerun). The keypoints of every set were identical before and after, to the bit, on all three machines.

- **The RTX 6000 Ada's p99: 5.1–5.7 → 1.7–2.0 ms.** `--hold-gpu-clock-blocks auto` drops one spinning block after 10 s at full clock, and puts it back when the clock falls. On the RTX 6000 Ada the clock falls at once with none, so every try cost about 1.3 s of sets 3–4 times slower, and the tries kept coming (4 block changes per minute). Now, when a try at fewer blocks turns out too few (the clock falls again within those 10 s), that count becomes the GPU's fewest: `auto` doesn't try it again, in this run or in later runs on the same GPU, until the computer restarts. It keeps that in `gpu_clock.json` in `--engine-cache` (by default `~/.cache/campy/engines`), by the GPU's UUID, with the time the computer started. A restart forgets it, because a restart can bring a GPU's clock back by itself: the Pro Max Slim's RTX 2000 Ada kept its full clock with no block spinning right after a restart, not after two days up. So the first run on a GPU after a restart still tries once, 10 s in (p99 3.0–3.4 ms in that run, one 1.3-s stretch); every later run had no slow set at all: p99 1.71–1.97 ms, the slowest set 2.0–2.35 ms (it was 5.1–8.1). The median was unchanged (1.60–1.61 ms untimed).
- **The Pro Max Slim: p99 6.4–6.5 → 5.6–5.8 ms.** Today its RTX 2000 Ada needs 1 block too (it has been up for days), and before, `auto` went back and forth between 0, 1 and 2 blocks (5–6 changes a minute, 2 blocks a third of the time). It now learns 1 on the first try and stays there; the median went 5.53–5.55 → 5.49–5.50 ms. After a restart it will try 0 again, which is what it needed then.
- **The EVO-X2's first set: 17–57 → 7.7–8.1 ms, nothing skipped.** A spin is `torch.cuda._sleep`, a loop that counts the GPU's clock cycles. On NVIDIA the 5,000,000 cycles it spun take about 2 ms at full clock. On ROCm the counter it reads runs at a fixed 100 MHz, so on the EVO-X2 each spin took 50 ms (measured: 50.0 ms, every time). The first set comes while the 4 blocks that spin during the wait for the feed are still spinning, and it waited for one of their spins to end: 25–56 ms, a random part of 50, as measured. After it only 1 block spins, which doesn't hold up the sets. Waiting for the spinners' first spin before the first set didn't help (tried: 51–53 ms). On ROCm a spin is now 200,000 cycles, 2 ms as on NVIDIA. In 4 runs the first set took 7.7–8.1 ms (before, in the same session: 17–56 ms) and no set was skipped (before: 1–3 per run); the median and p99 stayed 5.46–5.48 / 5.60–5.64 ms, so the shorter spins keep the chip as fast as the long ones did.

- **What's left.** The copy out of shared memory (0.17–0.28 ms) could be skipped by registering the shared-memory rings as pinned GPU memory and uploading straight from a ring's slot, but that saves less than 0.3 ms of latency. Peak finding (0.3 + 0.3 ms on the EVO-X2) could go inside the `torch.compile` region, but compiled floating-point sums may round differently, so the keypoints would no longer be exactly today's.

#### The clock hold's last try at fewer blocks, gone (pull request 325)

Pull request 152 left one slow stretch: in the first run on a GPU after its computer restarts, `--hold-gpu-clock-blocks auto` still tried spinning no block, 10 s in, to learn whether the GPU kept its clock without one. On these three cards it didn't, and that run had about 1–2 s of slow sets. For closed-loop work the worst case counts, not the median, so since this pull request `auto` never spins fewer blocks while the frames come: it starts at 1, adds a second if the clock still falls, and keeps it. Nothing else changed: the same models, the same work, the same order.

Measured on 7 November 2026 on campy 2.6.0 (dev `ec48d0a`, "before") and the same with this change ("after"), 12-minute replays of the 5-mouse recording (3 cameras, 60 fps, 3D, the replay starting over every 60 s), about 43,200 sets each, under the rig lock, every run `RIG_CLEAN`. "First run" means the hold's memory of the GPU (`gpu_clock.json`) was emptied first, as after a restart. ms per set, as `campy-live` logs it (upload to results back); the GPU's clock and power were read every 50 ms (`bench/live_clock_hold_check.py`).

| | First run, before | First run, after | Later runs, before (1 remembered) |
|---|---|---|---|
| **RTX 6000 Ada** (Precision 7875), p50 / p99 / p99.9 | 1.69 / 1.80 / **3.45** | 1.69 / 1.79 / **1.94** | 1.69 / 1.79 / 1.88 |
| RTX 6000 Ada, slowest set | **6.38** | 4.60 | 5.40 |
| RTX 6000 Ada, the try's slow stretch | 1.0 s, 60 sets of 3.2–5.3 ms, clock down to 975 MHz | none (clock never below 2,505 MHz) | none |
| **RTX 4000 Ada** (Precision 7875), p50 / p99 / p99.9 | 3.34 / 3.50 / **5.26** | 3.34 / 3.49 / **3.63** | not measured |
| RTX 4000 Ada, the try's slow stretch | 1.4 s, 84 sets of 3.7–5.9 ms, clock down to 1,215 MHz | none (clock never below 2,385 MHz) | |
| **RTX 2000 Ada** (Pro Max Slim), p50 / p99 / slowest | 5.59 / 5.80 / 6.87 | 5.60 / 5.76 / 6.71 | 5.60 / 5.76 / 6.25 |
| RTX 2000 Ada, the try's slow stretch | 2.0 s, 114 sets of 6.2–6.9 ms (clock 2,010 MHz), then 10 s of 2 blocks (+0.17 ms a set) | none (no block change) | none |

- **What a try did.** On the RTX 6000 Ada, `auto` dropped its block at 10.0 s. For 1.75 s nothing happened (the sets stayed at 1.67 ms, the clock at 2,730 MHz, the power fell from 128 to 108 W); then the clock fell to 975–1,035 MHz, and every set took 3.2–5.3 ms. Half a second later `auto` saw it (two slow reads) and put the block back, and the clock was up again 0.5 s after that. On the Pro Max Slim the clock only fell to about 2,000 MHz, but it came back slowly, so `auto` added a second block too, which it then spun for 10 s.
- **The keypoints are identical.** Every set with the same frame number in a before and an after run had the same centroids, keypoints and confidences, to the bit: 43,199 of 43,199 sets on the RTX 6000 Ada and on the RTX 4000 Ada, 43,197 of 43,197 on the Pro Max Slim.
- **What the block costs.** A spinning block costs the models 0.02–0.16 ms a set when the clock is up anyway. Measured with a second block, 3 minutes each, `--hold-gpu-clock-blocks 1` against `2`: RTX 6000 Ada 1.67 → 1.70 ms, RTX 4000 Ada 3.31 → 3.41 ms (55.6 → 58.8 W), Pro Max Slim 5.60 → 5.76 ms (p99 5.76 → 5.99, 41–42 W either way). The RTX 6000 Ada's power moves 123–136 W from one run to the next at the same setting, so the best measure of its block is the try itself: 128 W with it, 108 W in the 1.75 s without it before the clock fell, about 20 W. With no block at all, the Pro Max Slim's card ran at 1,845 MHz and 6.86 ms a set (p99 7.32 ms, 4 sets skipped in 3 minutes) at 28.7 W: today it needs its block. A GPU that keeps its clock with none, as this card did right after a restart in October, can still run with none: `--hold-gpu-clock-blocks 0`.
- **What's left on the Precision 7875.** Nearly every 12-minute run on either of its cards, before or after, had one stretch of about 8 s, 6–8 minutes in, in which one set every 0.4–0.55 s took 2–6 ms, at full clock and with no block change. It isn't the clock hold. It is Dell's TechHub agent, which reads the PC's embedded controller through the BIOS every 15 minutes, and the BIOS can stop every CPU core while it works ([Hardware guide](hardware-guide.html), "On a Dell PC, Dell's TechHub agent slows live tracking every 15 minutes"). The few slow frame-to-3D times (up to 21 ms) are the replay's: they come in the first frames after it opens its videos again, every 60 s; without those, frame to 3D was at most 8.4–10.1 ms on the RTX 6000 Ada and 11.5–12.1 ms on the Pro Max Slim.

## Running the models faster: compiled engines (on by default in campy-live)

`campy-live` used to run both models in plain PyTorch, in fp16. In PyTorch every layer of a network is its own small GPU program: a convolution writes its result to memory, and the step after it (adding the bias, the activation, the upsampling) reads it back. A *compiled engine* fuses those steps into one program and picks the fastest one for the exact image size, so far less goes to and from memory. CUDA graphs (`campy-live --cuda-graphs`) only cut the cost of *starting* each program; fusing is the other half.

`bench/compiled_bench.py` measures this on the trained models above, with the replay videos as input. It times only the two networks (preprocessing, cropping and peak finding stay in PyTorch, as in `campy-live`), 60 sets a second with the GPU clock held, and compares the output with PyTorch in full precision on 500 sets of 3 frames. Per set of 3 frames with 5 mice (15 crops), median / p99:

| Machine | PyTorch fp16 (now) | + CUDA graphs | `torch.compile` | TensorRT fp16 | MIGraphX fp16 |
|---|---|---|---|---|---|
| EVO-X2 (Radeon 8060S) | 11.1 / 11.3 ms | 11.1 / 11.3 ms | **4.3 / 4.4 ms** | – | 11.1 / 11.2 ms |
| RTX 6000 Ada | 5.1 / 6.5 ms | 2.1 / 2.2 ms | 1.7 / 1.9 ms | **1.2 / 1.6 ms** | – |
| RTX 4000 Ada | 7.3 / 9.5 ms | 5.6 / 5.8 ms | 4.2 / 4.5 ms | **2.7 / 2.8 ms** | – |
| RTX 2000 Ada (Pro Max Slim) | 10.9 / 11.2 ms | 10.2 / 10.2 ms | 7.4 / 7.9 ms | **4.5 / 4.7 ms** | – |

- **On the EVO-X2, `torch.compile` makes the networks 2.6 times faster** (11.1 to 4.3 ms per set), with the same accuracy as fp16 PyTorch. Most of the gain is the upsampling step, which PyTorch runs slowly on this GPU (3.4 of 11.8 ms in fp32) and the compiler fuses into its neighbours. AMD's own engine, MIGraphX, gained nothing on this GPU.
- **On NVIDIA, TensorRT is fastest**, then `torch.compile` (max-autotune mode), then CUDA graphs. On the Pro Max Slim's RTX 2000 Ada it saves 6.4 ms per set (10.9 to 4.5 ms), enough to bring the 5-mouse live pipeline (16.5 ms per set by default, too close to 60 fps) well under the frame time. `campy-live --fixed-crops --cuda-graphs` alone already brings it to 12.6 ms, with nothing skipped (live-tracking.md, "Fixed crops"). On the RTX 6000 Ada the networks are already fast, so the gain in milliseconds is small.
- **int8 isn't worth it.** On the NVIDIA cards TensorRT int8 was at most 0.3 ms faster than fp16 and moved 15.6% of keypoints by more than 1 pixel (p99 4.4 px). MIGraphX's int8 gave exactly its fp16 output, so this GPU doesn't run it in int8 at all.
- The timings don't depend on the weights: random weights of the same shapes gave the same times with CUDA graphs and the compiled engines (within 0.05 ms).

A compiled engine is built for a fixed number of crops, while the number of animals found changes from set to set. `campy-live --fixed-crops` (pull request 126, on by default with a GPU) always runs `--max-instances` crops per frame, padding the missing ones, which is what an engine needs. `campy-live --engine` (pull request 133) runs the networks this way, and since pull request 147 its default, `auto`, does so on every GPU with the packages: TensorRT on NVIDIA where it is installed, otherwise `torch.compile`. Live, with 5 mice on 3 cameras at 60 fps, a set took 10.6 → 5.9 ms on the EVO-X2, 12.6 → 5.8 ms on the RTX 2000 Ada, 6.4 → 3.4 ms on the RTX 4000 Ada and 2.7 → 1.6 ms on the RTX 6000 Ada, with tracking exactly as close to the offline SLEAP predictions as before. Where no engine can be made, `campy-live` says why and runs the networks in plain PyTorch. Start-up times, caches and the accuracy comparison: [Compiled networks](live-tracking.md#compiled-networks---engine-on-by-default-with-a-gpu).

**fp16 used to lose a few animals; sleap-nn 0.3.5 keeps them.** Up to 0.3.4, sleap-nn's centroid peak finder kept a pixel only if it was strictly higher than all 8 of its neighbours. In fp16 the two top pixels of a peak sometimes round to exactly the same value, and then that animal had no centroid in that frame. This happened to 0.6–0.9% of centroids in every fp16 engine, PyTorch included (`campy-live`'s default), always with exactly two tied pixels per lost centroid, and never in fp32.

From pull request 132, `campy-live` broke such a tie itself: of two equal top pixels it kept the first in reading order. sleap-nn 0.3.5 fixed it upstream ([talmolab/sleap-nn#782](https://github.com/talmolab/sleap-nn/pull/782), reported from campy) with a slightly different rule: a flat top of equal pixels that fits in a 2×2 block (2 pixels, an L of 3, or all 4), with every pixel around it lower, is one peak, at the mean of its pixels; a wider flat top, or one next to a higher pixel, gives none. sleap-nn then refines the peak around the pixel that mean rounds down to, which for most ties is the same first pixel campy kept. Since pull request 318, `campy-live` needs sleap-nn 0.3.5 and uses its rule: campy's own patch and `--strict-peaks` are gone, and `--fixed-crops` finds its peaks by the same rule, with fixed shapes (`campy/peaks.py`), so both find the same peaks at the same points. A peak without a tie is found exactly as before.

Measured with `bench/tied_peaks_check.py` on the 5-mouse replay (3 cameras, all 3,600 sets, 53,652 centroids in fp32), which runs sleap-nn 0.3.5 with each rule:

| | EVO-X2 | RTX 6000 Ada |
|---|---|---|
| fp16, sleap-nn 0.3.3's rule: centroids lost | 397 (0.74%) | 359 (0.67%) |
| fp16, campy's rule (pull request 132): lost / extra | 0 / 2 | 1 / 2 |
| fp16, sleap-nn 0.3.5's rule: lost / extra | 1 / 0 | 2 / 1 |
| campy's rule → 0.3.5's: keypoints moved, of 642,081 | 576 (87 by more than 1 px, the largest 159 px) | 108 (107 by more than 1 px, the largest 9.9 px) |
| 0.3.5's rule run twice | identical | identical |
| fp32, campy's rule vs 0.3.5's | identical | identical |

- The centroids still lost aren't ties: the one on the RTX 6000 Ada with campy's rule was a frame with six peaks for five places (`--max-instances 5`), the 5th and 6th scored 0.6560 and 0.6562, and fp16 kept the other one. sleap-nn 0.3.3's peak finder did the same.
- When one more or one fewer mouse is found in a set, the centered-instance model runs on a different number of crops, and in fp16 the other mice's keypoints in that set can then change, as they do in fp16 whenever the number of mice found in a set changes.
- Before the tie fix, a recovered mouse's centroid was up to 8.6 px from fp32's, because sleap-nn's sub-pixel refinement leans toward whichever of the two pixels is kept. Its crop moves with it, and its keypoints were 1.1–1.2 px from fp32's at the median (p99 6.6–6.8 px). Without the fix, that mouse had no keypoints at all in that frame.

`campy-live` and `campy-infer` before (sleap-nn 0.3.3 with campy's fixes) and after (sleap-nn 0.3.5), on one camera of the replay (3,600 frames, 17,866 mice in fp32), with `bench/offline_infer_bench.py compare`:

| | EVO-X2 | RTX 6000 Ada |
|---|---|---|
| fp32, fixed crops and sleap-nn's own layer | identical | identical |
| fp16, fixed crops in PyTorch: mice found only before; keypoints identical; moved > 1 px | 1; 99.99%; 0 | 1; 99.98%; 35 (up to 6.1 px) |
| fp16, sleap-nn's own layer | 1; 99.65%; 8 (up to 3.3 px) | 1; 99.59%; 39 (up to 6.1 px) |
| fp16, fixed crops with `torch.compile` (EVO-X2) / TensorRT (RTX 6000 Ada) | 2; 99.96%; 22 (up to 6.1 px) | same engines: 0; 99.98%; 36 (up to 5.8 px). Engines built again: 0; every keypoint a little different (median 0.003 px), 1.2% > 1 px: a new TensorRT build of the same network rounds differently |
| fp16 against fp32, fixed crops: mice missed / extra, before → after | PyTorch 0 / 2 → 0 / 1; `torch.compile` 0 / 2 → 1 / 1 | PyTorch 0 / 0 → 1 / 0; TensorRT 2 / 1 → 2 / 1 |
| fp16 against fp32, fixed crops in PyTorch: keypoints moved > 1 px, before → after | 2.03% → 2.03% | 1.05% → 1.05% |

So 0.3.5's rule drops a mouse now and then that campy's kept (a wider flat top, or one next to an equally high pixel), and finds fewer extra ones; the keypoints are as close to fp32's as before.

Live, the rig check's 5-mouse replay with 3D (3 cameras, 60 fps, 3,600 sets), two runs each way: on the EVO-X2, tracking was exactly as close to offline SLEAP before and after (2D median 3.8 px, 3D median 4.2 mm, 2 identity switches, nothing skipped), and a set took 0.1 ms longer (inference p50 5.5 → 5.6 ms, frame to 3D p50 7.1 → 7.2–7.3 ms): the flat-top rule takes a few more GPU steps than the old one. On the RTX 6000 Ada (30 s replays, timing only: this rig's check has no offline comparison), nothing skipped either way, inference p50 1.6 → 1.7 ms and frame to 3D p50 4.6 → 4.6–4.7 ms; one of the two runs after had a p99 of 5.3 ms (the other 1.8 ms, before 1.7). Offline, frames per second were within 1.5% of before on both machines (`torch.compile` 477 → 470 on the EVO-X2, TensorRT 547 → 547 on the RTX 6000 Ada); fp16 fixed crops in plain PyTorch without a CUDA graph, which `campy-live` doesn't use by default, 461 → 445 on the RTX 6000 Ada (3.5% slower: the extra GPU steps, on Windows).

To check a machine:
```
python bench/tied_peaks_check.py --centroid <centroid model folder> --instance <instance model folder> \
    --videos cam1.mp4 cam2.mp4 cam3.mp4
```

To measure a machine (see the script's help for the engines and what each needs installed):
```
python bench/compiled_bench.py --centroid <centroid model folder> --instance <instance model folder> \
    --videos cam1.mp4 cam2.mp4 cam3.mp4 --engines eager-fp16,graph-fp16,compile-ma,trt-fp16
```

## Finding the frames a model gets wrong (`campy-live-flag`)

A model trained on other rigs' videos makes its own mistakes on a new rig: a camera that keeps missing a mouse in one corner, a side view where skeletons land on the wrong mouse. The fastest fix is to label a few of those frames and train again. Labelling only nine frames from one rig removed most of the false detections there. `campy-live-flag` finds those frames for you, from `campy-live`'s log, after the recording:

```
campy-live-flag campy-live_<date_time>.npy --budget 25
```

It doesn't change `campy-live` or slow it down: everything it needs is already in each row of the log (the animals each camera found, their scores, and, with `--calibration`, which detection is which animal in each camera, the 3D pose and how well the cameras agree). For each set of frames and each camera it flags:

| Flag | What happened | Needs 3D |
|---|---|---|
| `missed` | Two or more other cameras saw an animal and its 3D pose falls inside this camera's picture, but this camera found nothing there. The model missed it, or something hid it. | yes |
| `swap` | Two animals' identities swapped from one set to the next. | yes |
| `jump` | An animal's 3D position jumped more than 50 mm in one set (a wrong match). | yes |
| `unmatched` | A detection that the 3D matched to no animal, though there were no more detections than animals: the cameras disagree on where the animals are. | yes |
| `disagree` | One camera's skeleton is more than 15 px from where the animal's 3D pose puts it. | yes |
| `extra` | More detections than animals (seen only when `--max-instances` is above the number of animals, as `campy-session` sets it with 3D since pull request 656). | no |
| `fewer` | Fewer detections than animals. | no |
| `low_score` | A detection whose points scored under 0.5 (the median). | no |

A mistake usually lasts many sets in a row: a mouse missed for a second is 60 sets at 60 fps. Flags of the same kind in the same camera less than a second apart count as one *event*, and each event offers one set to label. From those it picks `--budget` sets (25 by default, about an hour of correcting 3 mice in 3 cameras):

- 10% at random from the whole recording, so the labels aren't all hard cases and mistakes no flag catches still turn up;
- the rest from the events, one kind of mistake at a time in turn (`missed` first), the cameras taking turns within each kind. Each pick is the event *least like* the sets already picked: where the animals are in each camera's picture, how many each camera found, and how close together they are. That avoids picking 25 near-identical frames of the same huddle;
- no two picks closer than 2 s;
- no set that `campy-label-pack` would leave out: one in a training minute within 3 s of a test minute (its guard band, below), so no pick is lost. `campy-live-flag` finds the recording from the log's `campy-live-session.json`, or the log's own folder, or `--recording`. Without the recording on the computer, it picks no set within 3 s of any minute line (about 10% of the sets). An event whose best set is in the band gives its best set outside it.

A set is labelled whole, every camera's frame of it. That gives three training images, and lets the 3D check the corrections.

It writes `flags.csv` (every flag, with where in the picture it is: for `missed`, where the animal should have been), `events.csv` and `sample.json` (the picks and why each was picked) into `<log>_flags/`, and prints how often each kind of mistake happened in each camera, a quick health check of a model on a rig. Give several logs to pick one sample from several recordings. It needs only numpy and scipy, and takes about a second for a 2-minute log and about 20 s for an hour. Run `python -m pydoc campy.liveflag` for every option.

If the calibration file named in the log's summary isn't on the computer, give it with `--calibration`. Without it, `missed` can't be worked out, and `disagree` uses the log's own reprojection errors, without saying which camera is wrong. A log made without `--calibration` gets only the `extra`, `fewer` and `low_score` flags.

**On the Dell Pro Max Slim FCS1250.** A 10-minute recording of 3 mice (3 cameras, 30 fps) was replayed through `campy-live` with 3D and the models trained on the 10,223-frame set: the centroid model with output stride 2 and a 10 px spread, and the 160 px centered-instance model. `--max-instances 5` let extra detections show. `campy-live-flag` read the 17,996 sets in under 3 seconds:

- 4,654 sets (26%) had at least one flag.
- No identity swaps, and no detections the 3D left unmatched. 105 sets (0.6%) had a 3D jump, in 26 events.
- Camera 2, the side view, was the weakest:

| Camera | Missed a mouse the others saw | Fewer than 3 | More than 3 | Low score | Disagrees with the 3D |
|---|---|---|---|---|---|
| Camera 0 | 1.2% | 2.5% | 3.7% | 2.7% | 1.3% |
| Camera 1 | 0.1% | 0.4% | 4.8% | 2.9% | 0.4% |
| Camera 2 | 4.8% | 6.0% | 10.0% | 6.0% | 2.5% |

A budget of 40 sets (round one: enough that about a third can become the rig's test set) took 6 for each of the six kinds of flag found and 4 at random, spread over the whole recording.

**On the Dell Pro Tower Plus, 3 mice (3 December 2026).** A 25-minute recording of 3 mice in the 8-camera box at 60 fps, tracked live with 3D by the pair trained for 2 mice (the centroid model fine-tuned on pseudo-labels, the 128 px centered-instance model with 24 filters), `--animals 3 --max-instances 3`. Two stretches weren't the model's doing: the first 115 s, with only 2 mice in the box while tracking expected 3, and 94 s with a hand in the box and then the box slid out of place. They are the only stretches where `campy-live`'s cage check (`outside_cage` in the log) found anything: 1,607 and 3,179 sets, and none in the rest. They flag every camera at once for as long as they last, so leave them out of the sample (pick from the rest, or drop their rows from `flags.csv` before sampling): counting them, 89% of the sets were flagged; without them (12,541 sets), 75%. In the rest:

- No identity swaps and no unmatched detections; 18 sets (0.02%) had a 3D jump.
- One camera's skeleton far from the 3D was the most common flag: the side camera on the right in 28.5% of sets, the top cameras in 4–16%. A new calibration taken the same day put every camera within 1 mm and 0.17° of the 24-day-old one the run used, so these flags are the model's, not the calibration's.
- The rear top camera missed a mouse the others saw in 8.2% of sets, a side camera found fewer than 3 in 13.5%.

**Budget in camera frames, not sets.** Correcting is done frame by frame, so with 8 cameras a set is 8 frames to correct. This round packed 16 sets, 128 frames: at the rate of 25 three-camera sets (75 frames) an hour, about 1 hour 45 minutes. Lower `--budget` for rigs with more cameras.

## Labelling them in LUC3D (`campy-label-pack`, `campy-label-merge`)

`campy-label-pack` turns the sets `campy-live-flag` picked into one file to correct in [LUC3D](https://github.com/talmolab/luc3d), with `campy-live`'s predictions already on them, so labelling means correcting, not starting from nothing. Run it in the inference environment (it needs `sleap-io`, which comes with sleap-nn):

```
campy-label-pack <log>_flags/sample.json --recording <recording folder> --name <rig>_<date> \
    --test-package tests/<rig>.test.pkg.slp --train-package <training package>
```

It writes `<name>/<name>.pkg.slp` next to `sample.json`:

- **The name is the round's.** The training and test packages keep each round by this name, so each round needs its own. Without `--name`, it is the recording's name and the start of a hash of `sample.json`, so a second round from the same recording gets another name. With `--test-package`, a name already in the test package is refused.
- **It checks that each log is its recording's.** The log's frames must have the same host-clock times as the recording's videos (as `campy-live-export` checks), and each picked set must be the log's row for that campy frame. A sample of several logs needs the logs' calibrations and node names to match; pack each log on its own when the rig was calibrated again between them. When a log isn't where the sample says (another computer), the log beside the flags folder is used, but not when two of the sample's logs share its file name (`campy-session` names every log `campy-live.npy`).

- **The frames are in the file**: every camera's frame of each picked set, as PNG, so exactly the video's pixels. It opens on any computer, without the recording's videos. Frame 0, 1, 2, … of the package are the picked sets in order; `sets.csv` says which recording, campy frame and video frame each one is, why it was picked, and its flags.
- **The predictions are on them**: each camera's detections, and with 3D each animal's identity and 3D pose, grouped across the cameras. So LUC3D also shows where the 3D puts an animal in a camera that missed it.
- **The cage comes with it.** With 3D, when the calibration has a cage beside it (`<calibration>.cage.json`, from `campy-cage` or `campy-live-view`), the package carries it: in the file's provenance (`campy-cage`), and as `calibration.cage.json` beside the package's `calibration.toml`. It is there so LUC3D can stand its 3D view on the cage's floor, as it does for a recording folder with the cage beside its calibration; without it a package's box can show tipped over. LUC3D reads it from a package opened on its own (File ▸ Load SLP; [talmolab/luc3d#591](https://github.com/talmolab/luc3d/pull/591)), and when the package's folder also has `calibration.cage.json`, the package's own copy wins. The cage is stored with every camera's position it was measured against, so a reader can move it with the cameras after LUC3D's Set as New Calibration, and drops it when the cameras were replaced instead (the rule is `pose3d.RigidMove`, [The cage file](cage-file.md)). Both copies are under the package's camera names (campy's), as its `calibration.toml` is, with the same cage as named points and planes. The package's session has the cage too, as LUC3D's Define Planes nodes and planes, so LUC3D (luc3d.sleap.ai 1.0.6 included) draws its floor and walls in the 3D view ([The cage file](cage-file.md#into-a-slp-for-luc3ds-3d-view)). A cage drawn on another calibration is left out, and said. `--cage <file>` gives another cage, `--cage off` none.
- `--skeleton <training package>` writes the labels in the training set's nodes. The live models have no tail points, so those stay empty unless you add them.
- **Fragmented recordings work too.** campy records fragmented MP4 by default (`fragmentedVideo`), which has no index of its frames, so sleap-io can't read them by number. `campy-label-pack` first copies such a video into a plain MP4 in a temporary folder, stream for stream: no frame is decoded or changed, and it takes about 0.2 s per camera for 10 minutes. On a 10-minute, 3-camera Pro Max Slim recording, 40 sets were packed in 1.5 minutes. A recording cut short by a crash works too: only the frames its videos hold are used, and a set picked from the lost tail is left out ([Recordings](recordings.md#what-is-in-the-folder)).

**Correcting in LUC3D.** File > Load SLP > `<name>.pkg.slp` (nothing else to pick). Shift+Right goes to the next set. Correct each set in every camera:

- double-click an animal's predictions to make them your labels, then drag the points that are wrong (dragging a predicted point converts it too);
- where a camera missed an animal, double-click its projection there to make it a label, and drag the points into place;
- press T to triangulate again, to see where the cameras still disagree;
- delete detections that aren't an animal.

**Every prediction must become a label or be deleted.** A camera's frame that still has a prediction left in it isn't used for training: the mouse left unlabelled would teach the model there is no mouse there. When done, File > Save as `<name>.labels.slp` next to the package.

LUC3D can't open an embedded frame whose frame numbers or size are stored as 64-bit numbers, as `sleap-io` writes them ("Cannot mix BigInt and other types"). `campy-label-pack` stores them as 32-bit; packages made otherwise, the training packages included, don't open in LUC3D yet.

**Making training and test sets.** `campy-label-merge` reads what LUC3D saved and takes the frames out of the package:

```
campy-label-merge <name>.pkg.slp <name>.labels.slp --test-into tests/<rig>.test.pkg.slp \
    --train-into <training package> --train-out <new training package>
```

- **Test sets are kept apart for good.** `campy-label-pack` decides which sets are test sets (below). Test frames go to `<name>.test.pkg.slp` and, with `--test-into`, into that rig's test set, which only grows. They are for measuring models, never for training.
- **The rest go to `<name>.train.pkg.slp`**, and, with `--train-into`, into a copy of the training package (`--train-out`). The labels are written in that package's nodes, so run it once for the 15-node package (centroid model) and once for the 12-node one (centered-instance model). Give `--test-into` on one of the two runs only, the one whose nodes are the test package's; the test package is checked before anything is written:

```
campy-label-merge <name>.pkg.slp <name>.labels.slp --test-into tests/<rig>.test.pkg.slp \
    --train-into <15-node training package> --train-out <new 15-node training package>
campy-label-merge <name>.pkg.slp <name>.labels.slp --out <name>_12 \
    --train-into <12-node training package> --train-out <new 12-node training package>
```

- **A round goes in once.** A round already in `--train-into` or `--test-into` (the same labels merged again) is refused, so no frame is added twice. After correcting a round again, `--replace-round` replaces its frames there.
- **Points marked hidden are left out**, as SLEAP trains on them. That includes the points LUC3D fills in when a prediction becomes a label.
- **`<name>.merge.csv`** says what happened to each camera frame: taken, not finished (predictions left), untouched, or emptied (every prediction deleted and no label; left out unless `--keep-emptied`).

**Which sets are test sets.** About a third of each recording's minutes are test minutes, chosen by a hash of the recording's name and the minute (`--test-share`). The minutes are the recording's own: campy's frame number over the frame rate. So a set is on the same side in every log of the recording (a `campy-live` started late or restarted, a `campy-live.part2.npy` flagged on its own), in every round, whatever else is picked. A replay with emulated cameras counts the replayed clip's minutes and is keyed on the clip, so the clip is split the same way in every replay of it. Each loop counts from the clip's start again: the emulated camera counts the clip's frames as it opens (from the packets, nothing decoded: 0.2 s for 10 minutes at 60 fps) and writes them into `metadata.csv` as `clipFrames`. A replay recorded before that uses the clip's `frametimes.npy` when it is beside the clip.

- **A guard band.** A set in a training minute within 3 s (`--guard-s`) of a test minute is left out of the package, so no training frame is within 3 s of a test frame. `campy-live-flag` doesn't pick those sets, so none of its picks is lost to the band.
- **Packages already made.** `--test-package` (the rig's test set) leaves out a training set within 3 s of one of its frames. `--train-package` (the training package) leaves out a would-be test set within 3 s of a frame already trained on. Rounds packed before November 2026 counted minutes from the log's first set instead, so their test minutes fall elsewhere. Their test and training frames stay where they are; these two options keep new sets away from them.
- **`sets.csv`** says each set's side (`test`), the clock it was decided on (`split_source`, `split_s`) and why (`split`). `--old-split` packs a sample with the earlier split, only to pack again a sample that was packed with it.

On an hour of frames, logs started 0.5, 2, 10 or 30 s late now put every frame on the same side. With minutes counted from the log's first set, 0.4%, 1.8%, 8.9% and 26.7% of frames changed side, and 2.3% of training frames were within 2 s of a test frame.

Tried on a 30-second, 3-camera recording of 5 mice: 12 picked sets were packed in 18 s (15 MB). LUC3D opened the package with the predictions, identities and 3D on it. A set corrected and saved there was merged into the 1,000-frame 12-node training package in 5 minutes, mostly reading the 550 MB package over the network. The result read back as 1,003 frames, the new ones pixel for pixel the package's.

## Measuring a model on a rig's test sets (`campy-model-eval`)

Until now, a model's accuracy on a rig was judged by consistency: how well the cameras agree in 3D, and how often the count of animals is right. `campy-model-eval` measures it against labels instead: the rig's test sets from `campy-label-merge`, which are never trained on. Give it one pair of models, or several to compare (an old and a new one, say):

```
campy-model-eval tests/<rig>.test.pkg.slp --pair new=<centroid folder>,<instance folder> \
    --pair old=<centroid folder>,<instance folder> --out eval.json
```

It runs each set through `campy-live`'s own inference code, with `campy-live`'s defaults: the same preprocessing, fixed crops, the tie-tolerant peaks, fp16 and the compiled engines on a GPU. So the numbers are the models as `campy-live` runs them. Run it in the inference environment, on the rig's own GPU (under the rig lock). Any of `campy-live`'s options can follow `--live-args`, for example `--max-instances 3`. For each pair, and for each camera, it reports:

| Measure | What it is |
|---|---|
| missed | Labelled animals with no detection: no centroid within 50 px of the label's Trunk (`--match-px`), matched one to one. |
| extra | Detections that are no labelled animal, per camera frame. |
| wrong mouse | Animals found whose skeleton sits on another animal: their points' median distance from the label is over 30 px (`--wrong-px`). |
| node error | The distance of each labelled point from the model's, in pixels: median, p90, p99, and the share within 5 and 10 px. Points the model didn't place are counted apart. |
| grouped | Of the labelled animals seen in two or more cameras, the share whose detections `campy-live`'s 3D (the same tracker, started afresh on each set) put together as one animal, with no other animal's detections. |

Identity switches over time need labelled sequences, which single test sets aren't. Everything is also reported separately for the sets picked at random (the model as it meets the rig) and for those picked for a flag (the hard cases).

Checked with stand-in labels: the predictions `campy-live` logged on a 5-mouse replay, packed and merged as if they had been corrected. Run on a laptop CPU in fp32 against those labels:

- the models that made them (a 1,000-frame training set: the centroid model with output stride 2 and a 10 px spread, the 160 px centered-instance model) scored a median point error of 0.09 px, p99 4.75 px, 0.6% missed and no wrong mouse (the rest is fp32 on a CPU against fp16 on the rig's GPU);
- a pair with the same settings trained on the 10,223-frame set (plus 9 frames from another rig) scored 5.4 px median, 17.9% missed against those labels, and 8 wrong-mouse skeletons.

That says the tool measures what it should, not which model is better: stand-in labels are the first model's own predictions. Real numbers need real corrected labels.

## Trying a new model on a rig: the panel's model picker

A newly trained pair doesn't need the config edited. Name the folders that hold trained models in `panel.models`, in the rig profile or the config. The recording panel then lists every centroid and instance model in them, with its settings, date and validation score, and the pick holds for the recordings that panel starts ([Picking the live models on the panel](live-tracking.md#picking-the-live-models-on-the-panel)). A SLEAP training job's `models/` folder can be named as it is: the panel reads sleap-nn's `training_log.csv` there for the score. A model copied to the rig with only `best.ckpt` and `training_config.yaml` is listed without one.

## Does a model suit a rig? (`campy-model-fit`)

A model loses animals on frames that look unlike its training images: brighter, more saturated, recorded with another gamma ([Recording for a model](#recording-for-a-model)). `campy-model-fit` compares them before a recording, in two steps:

```
campy-model-fit stats <training package> --out <model folder> --gamma Off
campy-model-fit check <model folder> --recording <a short recording on the rig>
```

`stats` reads 300 labelled frames of the training package and writes `image_stats.json` into the model's folder. It records the spread of each frame's mean brightness, its 95th percentile and its share of saturated pixels, and the animals' brightness (the pixels within 10 px of their labelled points). It also writes `model.json` with the model's id: the first 12 hex digits of the SHA-256 of its `best.ckpt`, so a recording can name the exact model it ran.

`check` reads the first 10 s of each camera's video and its `metadata.csv`. It warns, per camera, when:

- its frames are darker or brighter than 90% of the training frames;
- it has far more saturated pixels;
- its animals (with `--log`, from `campy-live`'s keypoints) are over 25% darker or brighter than the training animals;
- its `cameraGamma` isn't the one the training videos had.

It exits with 1 when any camera got a warning.

On the 1,000-frame training set: frame mean brightness 14–33 (5th–95th percentile), animals 127. Against it, a 30-second replay of 5 mice on three cameras: one camera matched, two were brighter (mean 33 and 35), and on the brightest the animals were too (178 against 127).

## Recording for a model

- **Match the training images' brightness.** The training frames averaged about 24 out of 255. Frames about 8 times brighter, with many saturated pixels, lost most mice and produced hundreds of false detections, and frames half as bright lost about half. Set aperture, exposure and gain so live frames look like the training frames.
- **Gamma**: since October 2026 campy sets FLIR cameras to gamma 0.6 by default (`cameraGamma`). Before that its default turned the camera's gamma off, so older training videos were probably recorded that way. Gamma 0.6 makes dark and middle greys brighter. To match a model trained on older videos, set `cameraGamma: "Off"`, or check that the model still finds every animal. A config without `cameraGamma` gets a warning about this at startup, and each recording's `session.json` says which gamma it used and where it came from ([Recording folders](recordings.md)).
- **Video quality**: H.265 at quality 26 (Quick Sync, 30 fps) cost the models 1.6% of the animals they found in lossless video, against 3.7% at quality 30 and 7.7% at 34.
