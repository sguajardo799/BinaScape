# Spec Delta

## ADDED Requirements

### Requirement: Admission of external audio jobs
The HRTF-only restriction SHALL apply to render-derived jobs. At submission, a manifest line with `output_type: external_audio` and `input_source: external_audio`, produced by the directory degradation command, SHALL be admitted. A line with `output_type: external_audio` without that `input_source`, and any other ineligible `output_type`, SHALL still block submission with an explicit ineligibility reason.

#### Scenario: External audio job submitted
- **WHEN** a manifest line has `output_type: external_audio` and `input_source: external_audio`
- **THEN** the submission check admits it and the backend is invoked for it

#### Scenario: External output type without external source
- **WHEN** a manifest line has `output_type: external_audio` but no `input_source: external_audio`
- **THEN** the submission is blocked with an explicit ineligibility reason

#### Scenario: Render jobs unchanged
- **WHEN** a render handoff manifest contains a HARTF line
- **THEN** the submission is still blocked as before
