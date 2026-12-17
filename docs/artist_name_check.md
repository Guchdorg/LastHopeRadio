# Artist name collision check

Method: web search of each name in quotes plus "band"/"singer"/"discogs" (150 names from `content/artists.yaml`). The search engine is general web search, not Discogs directly, so CLEAR means no real act was found, not proof none exists. Obscure local acts or pre-internet releases could be missed. Recommend a quick Discogs/MusicBrainz spot-check of the generic-sounding names (Stonecutter, Fuzzbucket, Mad Tuesday, Static Orchard, Digital Zoo, Tin Cathedral) before release.

## Summary

- CLEAR: 136
- MINOR: 10
- COLLISION: 4

## Proposed replacements for COLLISION names

All searched; no real act found.

| id | current | replacement 1 | replacement 2 |
|---|---|---|---|
| a041_marcus_kane_band (Detroit, 1979-87, gritty bar-room rock) | Marcus Kane Band | Marty Kovac Band | Rudy Kessel Band |
| a031_stonecutter (Birmingham AL, 1971-83, heavy boogie) | Stonecutter | Slag Heap (a Last.fm page exists with no bio or releases; effectively clear) | Red Mountain Boogie (only unrelated Red Mountain old-time/bluegrass acts exist) |
| a125_vera_lux (New York, 1981-86, cool new wave) | Vera Lux | Mara Vesper | Odile Strand |
| a143_zion_hill_harmonizers (Birmingham AL, 1955-75, gospel quartet) | Zion Hill Harmonizers | Shiloh Road Harmonizers | Bethel Ridge Jubilees |

Note: renaming a031 "Stonecutter" may be unnecessary if the Louisville "Stonecutters" metal band is judged too obscure, but it is the same state and nearly the same word, so renaming is safer.

## All names

| id | name | class | evidence |
|---|---|---|---|
| a001_rust_county_line | Rust County Line | CLEAR |  |
| a002_june_halloway | June Halloway | CLEAR |  |
| a003_the_mason_street_crew | The Mason Street Crew | CLEAR |  |
| a004_darlene_tuckett | Darlene Tuckett | CLEAR |  |
| a005_wade_pruitt_and_the_dry_fork_boys | Wade Pruitt and the Dry Fork Boys | CLEAR |  |
| a006_callie_marsh | Callie Marsh | CLEAR |  |
| a007_lonnie_gaither | Lonnie Gaither | CLEAR |  |
| a008_birdie_and_roy_lyle | Birdie and Roy Lyle | CLEAR |  |
| a009_cumberland_switchback | Cumberland Switchback | CLEAR |  |
| a010_ray_don_whitlow | Ray Don Whitlow | CLEAR |  |
| a011_sue_ellen_overby | Sue Ellen Overby | CLEAR |  |
| a012_the_prewitt_brothers | The Prewitt Brothers | CLEAR |  |
| a013_marlene_cobb | Marlene Cobb | CLEAR |  |
| a014_dub_garrison | Dub Garrison | CLEAR |  |
| a015_the_lonesome_pike_ramblers | The Lonesome Pike Ramblers | MINOR | Resembles Lonesome Pine Fiddlers (real bluegrass act, 1938-66) but distinct: https://Www.wikipedia.org/wiki/Lonesome_Pine_Fiddlers |
| a016_gentry_vance | Gentry Vance | CLEAR |  |
| a017_faye_ledbetter_and_tom_oakes | Faye Ledbetter and Tom Oakes | CLEAR |  |
| a018_silver_spur_express | Silver Spur Express | CLEAR |  |
| a019_nell_bramlett | Nell Bramlett | CLEAR |  |
| a020_jimmy_ray_stallworth | Jimmy Ray Stallworth | CLEAR |  |
| a021_the_calloway_sisters | The Calloway Sisters | CLEAR |  |
| a022_buck_tolliver | Buck Tolliver | CLEAR |  |
| a023_painted_gate | Painted Gate | CLEAR |  |
| a024_ora_mae_kincaid | Ora Mae Kincaid | CLEAR |  |
| a025_copperhead_mile | Copperhead Mile | CLEAR |  |
| a026_johnny_vandergriff | Johnny Vandergriff | CLEAR |  |
| a027_tin_cathedral | Tin Cathedral | CLEAR |  |
| a028_velvet_hammer_union | Velvet Hammer Union | MINOR | Different names "Velvet Hammer" (Houston tribal rock, AllMusic: https://www.allmusic.com/artist/mn0000316480) and a St. Louis-area house band (https://stlmusicyesterdays.com/Velvet%20Hammer.htm); ours adds "Union" |
| a029_dirk_maloney | Dirk Maloney | CLEAR |  |
| a030_highway_sparrow | Highway Sparrow | CLEAR |  |
| a031_stonecutter | Stonecutter | COLLISION | "Stonecutters", Louisville KY sludge metal, 6 albums since 2006 (near-identical name, same state as station): https://metalmusicarchives.com/artist/stonecutters ; also Mad Marge and the Stonecutters (LA) |
| a032_gideon_flatt | Gideon Flatt | CLEAR |  |
| a033_mad_tuesday | Mad Tuesday | CLEAR |  |
| a034_lena_strickland | Lena Strickland | CLEAR |  |
| a035_the_ohio_fuse | The Ohio Fuse | CLEAR |  |
| a036_cobalt_mercy | Cobalt Mercy | CLEAR |  |
| a037_sundown_parade | Sundown Parade | CLEAR |  |
| a038_rex_halvorsen | Rex Halvorsen | CLEAR |  |
| a039_burnt_orange_sky | Burnt Orange Sky | CLEAR |  |
| a040_wolf_hollow | Wolf Hollow | CLEAR |  |
| a041_marcus_kane_band | Marcus Kane Band | COLLISION | "Marcus King Band" (Marcus King Band, SC southern rock/blues, major releases), one letter different: https://en.wikipedia.com/wiki/The_Marcus_King_Band |
| a042_sheila_navarro | Sheila Navarro | CLEAR |  |
| a043_paul_delacroix | Paul Delacroix | CLEAR |  |
| a044_evening_harbor | Evening Harbor | CLEAR |  |
| a045_lindsey_and_mark_aldridge | Lindsey and Mark Aldridge | CLEAR |  |
| a046_gentle_weather | Gentle Weather | CLEAR |  |
| a047_tom_whitacre | Tom Whitacre | CLEAR |  |
| a048_annette_fairbanks | Annette Fairbanks | CLEAR |  |
| a049_silver_lake_drive | Silver Lake Drive | MINOR | "Silver Lake Drive", Florida local R&B band, no releases found: https://gargoyle.flagler.edu/?p=1101 |
| a050_carter_lowell | Carter Lowell | CLEAR |  |
| a051_maple_street_social | Maple Street Social | CLEAR |  |
| a052_claire_dunmore | Claire Dunmore | CLEAR |  |
| a053_neal_everett | Neal Everett | CLEAR |  |
| a054_hollis_greer | Hollis Greer | CLEAR |  |
| a055_wren_ashby | Wren Ashby | CLEAR |  |
| a056_sparrow_hill_singers | Sparrow Hill Singers | CLEAR |  |
| a057_eli_montrose | Eli Montrose | CLEAR |  |
| a058_margaret_quill | Margaret Quill | CLEAR |  |
| a059_dell_and_josie_pardue | Dell and Josie Pardue | CLEAR |  |
| a060_barley_moon | Barley Moon | MINOR | "Barley Moon" is an album title by Ayreheart (2016), not an act: https://ayreheart.com/music/ |
| a061_amos_tenney | Amos Tenney | CLEAR |  |
| a062_sally_rudd | Sally Rudd | CLEAR |  |
| a063_tobias_finch | Tobias Finch | CLEAR |  |
| a064_lantern_creek | Lantern Creek | CLEAR |  |
| a065_opal_farnsworth | Opal Farnsworth | CLEAR |  |
| a066_neon_carousel | Neon Carousel | CLEAR |  |
| a067_dana_mercer | Dana Mercer | CLEAR |  |
| a068_chip_valentine | Chip Valentine | CLEAR |  |
| a069_glass_metro | Glass Metro | CLEAR |  |
| a070_kimi_laurent | Kimi Laurent | CLEAR |  |
| a071_rocket_summer_club | Rocket Summer Club | MINOR | Close to The Rocket Summer (Bryce Avary, notable act) but not identical: https://www.wikipedia.com/wiki/Bryce_Avary |
| a072_brent_ashworth | Brent Ashworth | CLEAR |  |
| a073_jordan_and_vee | Jordan and Vee | CLEAR |  |
| a074_crystal_avenue | Crystal Avenue | CLEAR |  |
| a075_mandy_kessler | Mandy Kessler | MINOR | Mandy Kessler, Brooklyn songwriter, Canvas Collective, no notable releases: https://soundbetter.com/profiles/535916-the-canvas-collective |
| a076_pastel_riot | Pastel Riot | CLEAR |  |
| a077_leon_whitfield | Leon Whitfield | CLEAR |  |
| a078_verna_lee_banks | Verna Lee Banks | CLEAR |  |
| a079_the_velvet_dials | The Velvet Dials | CLEAR |  |
| a080_curtis_hightower | Curtis Hightower | CLEAR |  |
| a081_bonnie_jean_foxworth | Bonnie Jean Foxworth | CLEAR |  |
| a082_sweet_harbor_revue | Sweet Harbor Revue | CLEAR |  |
| a083_marcellus_odom | Marcellus Odom | CLEAR |  |
| a084_toni_rae_pickett | Toni Rae Pickett | CLEAR |  |
| a085_lamar_and_denise_pryor | Lamar and Denise Pryor | CLEAR |  |
| a086_deacon_rhodes | Deacon Rhodes | CLEAR |  |
| a087_paper_lanterns_burn | Paper Lanterns Burn | CLEAR |  |
| a088_static_orchard | Static Orchard | CLEAR |  |
| a089_dim_hallway | Dim Hallway | CLEAR |  |
| a090_nora_pike | Nora Pike | CLEAR |  |
| a091_fuzzbucket | Fuzzbucket | MINOR | Only a Eurorack synth module named fuzzbucket; no music act found: https://modulargrid.net/e/synthcube-fuzzbucket |
| a092_hollow_cassette | Hollow Cassette | CLEAR |  |
| a093_the_third_shift | The Third Shift | MINOR | "Third Shift", Vermont wedding/cover band, no releases: https://www.TheBash.com/wedding-band/third-shift |
| a094_pale_antenna | Pale Antenna | CLEAR |  |
| a095_concrete_violets | Concrete Violets | CLEAR |  |
| a096_jade_sorenson | Jade Sorenson | CLEAR |  |
| a097_gravel_saint | Gravel Saint | CLEAR |  |
| a098_ricky_dale_hanover | Ricky Dale Hanover | CLEAR |  |
| a099_steel_town_hearts | Steel Town Hearts | CLEAR |  |
| a100_dakota_fenn | Dakota Fenn | CLEAR |  |
| a101_maggie_delaney | Maggie Delaney | CLEAR |  |
| a102_prairie_fire_highway | Prairie Fire Highway | CLEAR |  |
| a103_jack_loomis_and_the_night_shift | Jack Loomis and the Night Shift | CLEAR |  |
| a104_corn_belt_revival | Corn Belt Revival | CLEAR |  |
| a105_tommy_rourke | Tommy Rourke | CLEAR |  |
| a106_bluff_city_drive | Bluff City Drive | CLEAR |  |
| a107_big_eddie_moss | Big Eddie Moss | CLEAR |  |
| a108_mama_odessa_wray | Mama Odessa Wray | CLEAR |  |
| a109_slim_harlan_poole | Slim Harlan Poole | CLEAR |  |
| a110_the_delta_salt_kings | The Delta Salt Kings | CLEAR |  |
| a111_willie_lee_brandt | Willie Lee Brandt | CLEAR |  |
| a112_gutbucket_jones | Gutbucket Jones | CLEAR |  |
| a113_roxanne_teal | Roxanne Teal | CLEAR |  |
| a114_tin_roof_shuffle | Tin Roof Shuffle | CLEAR |  |
| a115_jubal_frye | Jubal Frye | CLEAR |  |
| a116_the_bell_creek_boys | The Bell Creek Boys | CLEAR |  |
| a117_roscoe_and_alma_teague | Roscoe and Alma Teague | CLEAR |  |
| a118_laurel_fork_mountain_band | Laurel Fork Mountain Band | CLEAR |  |
| a119_dwight_ellard | Dwight Ellard | CLEAR |  |
| a120_clinch_river_quartet | Clinch River Quartet | CLEAR |  |
| a121_ivy_dean_mullins | Ivy Dean Mullins | CLEAR |  |
| a122_rocky_branch_express | Rocky Branch Express | CLEAR |  |
| a123_hickory_bend_string_band | Hickory Bend String Band | CLEAR |  |
| a124_cold_harbor_switch | Cold Harbor Switch | CLEAR |  |
| a125_vera_lux | Vera Lux | COLLISION | "Vera Lux", German folk metal band (Nuernberg), exact name, released tracks: https://soundcloud.com/veralux |
| a126_the_parallel_aunts | The Parallel Aunts | CLEAR |  |
| a127_mirror_hotel | Mirror Hotel | CLEAR |  |
| a128_digital_zoo | Digital Zoo | CLEAR |  |
| a129_lazlo_kerr | Lazlo Kerr | CLEAR |  |
| a130_angular_sunday | Angular Sunday | CLEAR |  |
| a131_gloria_winslow | Gloria Winslow | CLEAR |  |
| a132_the_harlan_beaumont_trio | The Harlan Beaumont Trio | CLEAR |  |
| a133_dolores_quince | Dolores Quince | CLEAR |  |
| a134_lucky_ferrante | Lucky Ferrante | CLEAR |  |
| a135_ellis_marchand | Ellis Marchand | CLEAR |  |
| a136_sapphire_room_sextet | Sapphire Room Sextet | CLEAR |  |
| a137_harmon_lake_orchestra | Harmon Lake Orchestra | MINOR | "Harmon Lake", ND folk-pop trio (Voice contestant); ours adds "Orchestra": https://bozone.com/harmon-lake-a-fresh-blend-of-folk-pop-and-rock |
| a138_cal_sutherland | Cal Sutherland | CLEAR |  |
| a139_starling_keys | Starling Keys | CLEAR |  |
| a140_glen_ames_ensemble | Glen Ames Ensemble | CLEAR |  |
| a141_sandra_whitlock | Sandra Whitlock | CLEAR |  |
| a142_the_reverb_rangers | The Reverb Rangers | CLEAR |  |
| a143_zion_hill_harmonizers | Zion Hill Harmonizers | COLLISION | "The Zion Harmonizers", New Orleans gospel group since 1938, many albums; ours only adds "Hill": https://www.allmusic.com/artist/the-zion-harmonizers-mn0000581267 |
| a144_sister_odell_barnett | Sister Odell Barnett | CLEAR |  |
| a145_reverend_amos_pettigrew | Reverend Amos Pettigrew | CLEAR |  |
| a146_jordan_road_singers | Jordan Road Singers | MINOR | Similar to Cross Jordan Singers / Jordan Singers (gospel, reissued albums), not identical: https://www.deezer.com/en/artist/259811 |
| a147_faith_ann_corley | Faith Ann Corley | CLEAR |  |
| a148_mc_quickstep_and_dj_brass | MC Quickstep and DJ Brass | CLEAR |  |
| a149_lady_ember | Lady Ember | CLEAR |  |
| a150_easy_mike_rollins | Easy Mike Rollins | CLEAR |  |
