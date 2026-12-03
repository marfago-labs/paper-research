Feature: A debug log that is off until asked, and never holds my words
  As someone who sometimes needs to see what the plugin did
  I want to turn a log on, read it, and turn it off
  So that I can find out why something happened without my notes or searches ending up in a file

  Scenario: The log records what ran and why a command failed, leaves out the names I typed, and can be turned off and cleared
    Given a workspace just set up by init
    When I run debug status
    Then the output mentions "debug is off"
    And the output mentions "export: none"
    When I run debug on
    Then the command succeeds
    When I run graph validate
    And I run graph add --type tool --name "Secret Tool" --link-from "Private Idea" uses --source "my own notes" --status inferred
    Then the command exits with code 1
    When I run debug show
    Then the output mentions "\"command\": \"validate\""
    And the output mentions "\"command\": \"add\""
    And the output mentions "no entity matches"
    And the output does not mention "Secret Tool"
    And the output does not mention "Private Idea"
    And the output does not mention "my own notes"
    When I run debug off
    And I run debug status
    Then the output mentions "debug is off"
    When I run debug show
    Then the output mentions "\"command\": \"validate\""
    When I run debug clear
    Then the output mentions "log cleared"

  Scenario: Nothing is recorded while the log is off
    Given a workspace just set up by init
    When I run graph validate
    And I run debug show
    Then the command succeeds
    And the output does not mention "validate"
