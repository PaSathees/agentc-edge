# Requirements trace

Each requirement in [requirements.md](requirements.md), what state it is in, and what proves it. `tests/test_trace_table.py` keeps this true: every FR and NFR has a row, every test named here exists, and every built must-have names at least one test.

Status words:
- **built**: in the app and tested.
- **partly**: some of it is built; the note says what is not.
- **hub**: checked by measuring on the hub, not by a unit test.
- **later**, **dropped**: not in v1; requirements.md says why.

## Functional

| ID | Status | Proven by | Note |
|---|---|---|---|
| FR-01 | built | test_timers.py::test_clean_plugs_import_with_no_problems, test_timers.py::test_unreachable_plug_is_reported_and_the_others_still_import | |
| FR-02 | built | test_profile.py::test_hand_worked_week, test_profile.py::test_under_seven_days_gives_no_profile | |
| FR-03 | built | test_signals.py::test_a_timer_that_switches_on_for_nothing_is_drift | Now the drift signal, FR-34 |
| FR-04 | built | test_actuator.py::test_never_sent_to_access_none_or_a_must_run_device | |
| FR-05 | partly | test_actuator.py::test_a_hard_rule_is_checked_again_at_write_time, test_checks.py::test_a_latest_off_rule_is_read_on_the_clock | Hard rules: must run and latest off. Other rule kinds and soft-rule warnings are not built |
| FR-06 | partly | test_cli.py::test_find_prints_the_plugs_lines_in_address_order, test_notice_jobs.py::test_a_new_plug_without_a_card_is_one_hub_notice_that_opens_its_setup | No automatic scan; a new IP is not audited yet |
| FR-07 | built | test_signals.py::test_a_new_device_is_a_change_point, test_signals.py::test_the_same_device_is_no_change_point | |
| FR-08 | later | | Weather is not used yet |
| FR-09 | built | test_jobs.py::test_a_charger_left_on_is_saved_as_one_event, test_jobs.py::test_a_normal_night_saves_nothing, test_evals.py::test_ev01_is_desk_2s_first_left_on_night | |
| FR-10 | built | test_goal.py::test_off_track_raises_goal_drift_once_a_week_with_a_note, test_goal.py::test_the_status_is_kept_and_on_track_raises_nothing | |
| FR-11 | built | test_jobs.py::test_a_plug_that_stopped_answering_is_offline, test_jobs.py::test_a_timer_changed_on_the_plug_is_a_mismatch | |
| FR-12 | built | test_jobs.py::test_lost_contact_with_every_plug_is_one_site_event | |
| FR-13 | built | test_jobs.py::test_the_next_pass_finds_it_again_but_saves_nothing, test_jobs.py::test_an_outage_that_goes_on_is_reported_once | |
| FR-14 | built | test_assistant.py::test_a_draft_needs_a_known_action_and_device, test_look_pass.py::test_an_answer_needs_an_open_question_and_a_real_choice | v2: questions and chat drafts, not proposal rows |
| FR-15 | built | test_housemate.py::test_the_agent_looks_then_decides, test_housemate.py::test_at_the_step_limit_only_decide_is_offered, test_housemate.py::test_numbers_no_tool_gave_are_blocked | |
| FR-16 | built | test_planner_agent.py::test_out_of_reach_says_the_shortfall, test_planner_agent.py::test_the_plan_is_due_on_sunday_evening_or_on_goal_drift_and_retries_after_6_hours | |
| FR-17 | built | test_assistant.py::test_a_bad_habit_is_refused, test_review.py::test_a_draft_for_a_device_whose_timers_do_not_fire_or_are_gone_is_refused | The Assistant and the review chat; neither has a write tool |
| FR-18 | built | test_notify.py::test_a_question_becomes_one_message_with_its_choices_as_buttons, test_look_pass.py::test_an_unanswered_question_expires_12_hours_after_it_is_due | |
| FR-19 | built | test_actuator.py::test_watch_only_mode_records_and_sends_nothing | Called watch-only mode now |
| FR-20 | built | test_actuator.py::test_a_lost_write_puts_the_old_timers_back, test_actuator.py::test_a_timer_pair_goes_in_two_free_slots_on_first_then_read_back | |
| FR-21 | built | test_actuator.py::test_a_switch_off_is_sent_read_back_and_audited | |
| FR-22 | built | test_goal.py::test_the_status_is_kept_and_on_track_raises_nothing | |
| FR-23 | built | test_carbon.py::test_kgco2e_is_kwh_times_the_factor, test_tariff.py::test_month_bill_by_hand, test_kwh.py::test_kwh_is_how_far_the_counter_rose | |
| FR-24 | dropped | | |
| FR-25 | built | test_look_pass.py::test_a_habit_that_covers_the_signal_stops_the_look | |
| FR-26 | partly | test_devices_web.py::test_each_habit_shows_its_time_source_count_and_a_forget_button | View and forget; no edit |
| FR-27 | built | test_llm.py::test_every_step_is_traced_with_the_whole_conversation, test_trace_chats.py::test_the_assistant_records_trigger_model_tool_check_and_send | |
| FR-28 | built | test_llm.py::test_the_month_cap_stops_steps_before_they_are_made, test_llm.py::test_the_run_cap_stops_one_run_only | |
| FR-29 | later | | |
| FR-30 | built | test_setup.py::test_it_looks_at_the_power_then_drafts_a_card, test_setup.py::test_a_draft_keeps_the_cards_timer_reasons | |
| FR-31 | built | test_look_pass.py::test_an_answer_needs_an_open_question_and_a_real_choice | |
| FR-32 | built | test_actuator.py::test_a_switch_off_is_sent_read_back_and_audited, test_actuator.py::test_never_sent_to_access_none_or_a_must_run_device | |
| FR-33 | built | test_owner.py::test_a_that_is_normal_tap_becomes_a_habit_with_a_scope, test_look_pass.py::test_that_is_normal_saves_a_habit_and_says_its_scope | Free-text habits come from the Assistant |
| FR-34 | built | test_signals.py::test_a_timer_that_switches_on_for_nothing_is_drift, test_signals.py::test_use_soon_after_the_timer_is_no_drift | |
| FR-35 | built | test_signals.py::test_no_reading_for_5_minutes_means_the_logger_stopped | |
| FR-36 | built | test_owner.py::test_quiet_hours_are_23_30_to_07_00, test_owner.py::test_when_a_question_reaches_the_owner | |
| FR-37 | built | test_look_pass.py::test_an_unreachable_model_leaves_every_signal_waiting, test_look_pass.py::test_after_3_failed_tries_a_signal_is_parked_and_left_alone | |

## Non-functional

| ID | Status | Proven by | Note |
|---|---|---|---|
| NFR-01 | built | test_llm.py::test_the_month_cap_stops_steps_before_they_are_made | The cap enforces it; spend is read from traces |
| NFR-02 | built | test_jobs.py::test_a_normal_night_saves_nothing | The watch pass has no model client |
| NFR-03 | hub | | |
| NFR-04 | hub | | |
| NFR-05 | hub | | |
| NFR-06 | hub | | |
| NFR-07 | hub | test_security.py::test_containers_are_read_only_with_limits | compose.yaml caps memory; idle CPU is measured |
| NFR-08 | partly | test_notice_jobs.py::test_the_daily_prune_drops_old_notices | Readings are not downsampled yet |
| NFR-09 | hub | | |
| NFR-10 | built | test_store_events.py::test_a_failed_try_is_counted_and_the_third_parks_it, test_jobs.py::test_passes_missed_while_the_app_was_down_run_once | |
| NFR-11 | built | test_checks.py::test_a_made_up_number_is_found, test_housemate.py::test_numbers_from_a_tool_are_grounded | |
| NFR-12 | built | test_actuator.py::test_never_sent_to_access_none_or_a_must_run_device, test_actuator.py::test_watch_only_mode_records_and_sends_nothing | |
| NFR-13 | partly | test_security.py::test_every_post_but_sign_in_needs_a_signed_token, test_security.py::test_a_token_for_one_purpose_opens_no_other | The outside port scan is done by hand (SECURITY.md) |
| NFR-14 | built | test_llm.py::test_addresses_never_reach_the_model | |
| NFR-15 | later | | |
| NFR-16 | built | | ruff and basedpyright in CI; ruff PLR0915 holds functions to 40 statements |
| NFR-17 | built | test_trace_table.py::test_every_built_must_have_names_a_test | Coverage is 100% (pyproject.toml) |
| NFR-18 | built | test_config.py::test_one_tier_can_be_changed_alone | |
| NFR-19 | built | test_notify.py::test_a_question_becomes_one_message_with_its_choices_as_buttons | Phone and desktop, light and dark, are checked in the browser at each change |
| NFR-20 | hub | | docs/setup.md |
