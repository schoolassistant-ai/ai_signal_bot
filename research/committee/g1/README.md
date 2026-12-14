# Seed committee, generation 1: member artefacts (SHADOW ONLY)

Members of PREREG_FORWARD_COMMITTEE (I-019): member 1 = the live champion (research/champion/xs1-ref, seed 7, unchanged); members 2 and 3 = seeds 11 and 13 of the same recipe on the same fit window (trained_at 2026-10-30 17:00:00, 456523 fit rows = the champion's), made by the trainer job MONTHLY_SEEDVARIANTS on 2026-12-14 (code rm/B-seedvariants, 6442426). Never promotion candidates.

Recipe control of the run: OK (rows_diff 0.0, thr_diff L 0.017 / S 0.008, rank corr with a seed-7 refit L 0.994 / S 0.993, coins 64 vs 64).

| member | thr_L | thr_S | package version | package sha256 |
|---|---|---|---|---|
| seed 7 (champion, live) | 0.17684419016979153 | 0.24019796063847157 | files in research/champion/xs1-ref | see CHAMPION.json |
| seed 11 | 0.17431790857770554 | 0.24294667562061856 | spot-20261030-xs1-ref-s11-17e9e859 | 08b3ddb0f38914a5a25bb7b6762527a7b3c5f3a1827d35e3caab9d5b7221dc2f |
| seed 13 | 0.17158644334031062 | 0.24119537443532252 | spot-20261030-xs1-ref-s13-280291a7 | 4159e69924d1dfcbe0465db77f4579a22597e345d85b13ea24ad723d65d93f80 |

File sha256 (unpacked from the verified packages; spot_pack.verify_package passed):

| file | sha256 |
|---|---|
| seed11/model_L.txt | 737fd0090527a92a57cb8b63708bf29490b89ee97a70bdd909c86b32df8f1b74 |
| seed11/model_S.txt | 2797bde8a91972654e733c58fa11abafef9ae65df923da8fae1bd449f9e852f5 |
| seed11/meta.json | 2f5ecf60353dc4d0c6a4d055ebabd4e6f46f64ad7dddd49a03386e9c182825c0 |
| seed13/model_L.txt | 1f6e587155203cad3dadb350144c94394568c52341cc196b935403f8d1b62902 |
| seed13/model_S.txt | 88dd0a2446dc5a91ad6c7a93ffea5e90cda8dfcc479dea5a3d3ef65ba5d3325e |
| seed13/meta.json | 054cc7e5095d05f4e6d6a9a26d7205bd6da0e17f30a3a7b7b9ca028a2e1e95f8 |

meta.json of each member: the champion's 65 features (identical list), own thr_L / thr_S (q95 of the member's own train predictions), trained_at exactly '2026-10-30 17:00:00', feature_set xs1-ref, plus seed, shadow_only, seed_variant_of.

Run numbers (trainer log, 2026-12-14): rank corr with the champion out of sample (26398 rows after trained_at): seed 11 L 0.961 S 0.965, seed 13 L 0.956 S 0.972. Agreement out of sample, per side without ranking or cap: long, champion 308 signals, C1 keeps 251 (81.5 %), C2 keeps 284 (92.2 %); short, champion 934 signals, C1 keeps 597 (63.9 %), C2 keeps 761 (81.5 %); both sides together C1 keeps 848 of 1242 (68.3 %), C2 1045 of 1242 (84.1 %). I-018 (walk-forward, with ranking and cap) had C1 at 75.5 %, C2 at 88.7 %. Memory: peak 1.96 GB container, whole run about 3 minutes.
