Feature: A duplicate-check evaluation that fails when a name with one right answer is missed
  As a maintainer who changes how duplicates are found
  I want the build to fail when a known alias or a messy name is added as a new entity
  So that a change can't make the check lose a duplicate that has only one right answer

  Scenario: A messy name the check finds passes, and one it can't find fails and is named
    Given a pairs file "pairs.jsonl" with a messy pair from "Zorbit" to "zorbit " by "case"
    When I run the evaluation on "pairs.jsonl" with --strict
    Then the command succeeds
    And the output mentions "1 pairs."
    Given a pairs file "pairs.jsonl" with a messy pair from "Zorbit" to "Quentra" by "case"
    When I run the evaluation on "pairs.jsonl" with --strict
    Then the command exits with code 1
    And the error mentions "missed: ids"
    And the error mentions "Zorbit -> Quentra (messy: case)"
    When I run the evaluation on "pairs.jsonl"
    Then the command succeeds

  Scenario: A look-alike the check asks about is only reported, never a failure
    Given a pairs file "pairs.jsonl" with a "look-alike" pair of "different" from "Llama-3.2-1B" to "Llama-3.2-1B-Instruct"
    When I run the evaluation on "pairs.jsonl" with --strict
    Then the command succeeds
    And the output mentions "needless asks"

  Scenario: A damaged pairs file stops with a message, not a traceback
    Given the file "pairs.jsonl" contains the text "{not json\n"
    When I run the evaluation on "pairs.jsonl" with --strict
    Then the command exits with code 2
    And the error mentions "can't use the pairs at"
    And the error mentions "line 1"
    And the error has no traceback

  Scenario: The pairs written by hand are read with the others, as kinds of their own
    When I run the evaluation on the committed pairs
    Then the command succeeds
    And the output mentions "| hand look-alike |"
    And the output mentions "| two profiles |"
    And the output mentions "| look-alike |"

  Scenario: Of several pairs files, one that is missing is named and nothing is reported
    Given a pairs file "first.jsonl" with a "look-alike" pair of "different" from "A" to "B"
    When I run the evaluation with the pairs files "first.jsonl" and "second.jsonl"
    Then the command exits with code 2
    And the error mentions "no pairs at second.jsonl"
    And the output does not mention "Duplicate detection"
