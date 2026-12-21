# Replace the ETE Test Metrics Pipeline with a DISCO-Owned Solution

* **Status:** Proposed
* **Deciders:** The DISCO team
* **Date:** 2026-12-21

## Context and Problem Statement

On every push to `main`, the Quilt CI workflow packages the JUnit XML and coverage JSON reports
produced by test suites and uploads them to a Google Cloud Storage (GCS) bucket in the Ecosystem
Test Engineering (ETE) team's GCP project, using an ETE-owned service account. A scheduled GitHub
Action in the ETE-owned [ecosystem-test-scripts][1] repository then runs a reporter script that
parses these files, writes the results to a BigQuery dataset, and a Looker dashboard reads from that
dataset to show test and coverage metrics to DISCO.

<div style="background: #fff; padding: 1em; overflow-x: auto;">

```mermaid
%%{init: {"theme": "default"}}%%
flowchart LR
  ci["Quilt CI<br>(push to main)"] -- "uploads JUnit XML +<br>coverage JSON" --> gcs["GCS bucket<br>(ETE project)"]
  reporter["Scheduled reporter<br>(ecosystem-test-scripts)"] -- "reads files" --> gcs
  reporter -- "parses and loads" --> bq["BigQuery dataset<br>(ETE project)"]
  looker["Looker dashboard"] -- "reads" --> bq
```

</div>

The ETE team has since been disbanded, which leaves DISCO depending on infrastructure with several
drawbacks:
* The GCS bucket, service account and BigQuery dataset live in an ETE-owned GCP project that may be
  wound down without notice, which would silently end the flow of test results
* The reporter's [scheduled workflow][2] is a stopgap that the ETE [project plan][3] intended to
  replace with a Cloud Run service, but the reporter is still run on a schedule
* The metrics live in a Looker dashboard, which is not where the DISCO team usually looks at
  operational data, such as Grafana

Test metric reporting stopped silently in September 2026, with no new results appearing in Looker,
while the test files continue to be uploaded to the GCS bucket.

Going forward, how should DISCO store and report on its test data?

## Decision Drivers

**Early Detection and Diagnosis**\
The solution should make test instability visible, such as inefficient tests and failing trends, and
keep the test data needed to diagnose problems proactively.

**Team Ownership**\
The solution should be fully understood and owned by DISCO.

**Operational Reliability**\
The solution should not silently stop working, for example because GitHub disables a scheduled
workflow after a period of repository inactivity or because credentials on a service account expire.

**Maintenance Cost**\
The solution should minimize new services and code that DISCO needs to deploy, monitor and maintain.

## Considered Options

* A. Status Quo: Fix the Broken Workflow and Keep the Existing Setup
* B. Take Over Responsibility for DISCO's Test Metrics
  * B.1 Migrate the ETE Design to DISCO's Infrastructure and Complete the Project Plan
  * B.2 Move DISCO's Artifacts to DISCO's Infrastructure, Simplify the Reporting and Customize
    Visualization
* C. Abandon Test Metrics

## Decision Outcome

**Chosen Option: B.2 Move DISCO's Artifacts to DISCO's Infrastructure, Simplify the Reporting and
Customize Visualization**

DISCO will take over responsibility for its own test metrics, without taking over the shared
[ecosystem-test-scripts][1] project, which two other teams continue to use. The Quilt build will
upload the raw test reports to a DISCO-owned GCS bucket, parse them in a script that runs as a step
in the `main` workflow, and load the results into a DISCO-owned BigQuery dataset. DISCO will
visualize the data in Grafana, which is where the team prefers to look at operational data.

We chose this option because it best fulfills the decision drivers:
* **Early Detection and Diagnosis:** the parsed test results are in BigQuery and charted in Grafana,
  so instability and failing trends are visible as they develop, and the raw files kept in GCS let
  engineers diagnose the individual tests behind them
* **Team Ownership:** DISCO owns every part of the pipeline, from the raw files to the dashboard,
  and no longer depends on the ETE project
* **Maintenance Cost:** it migrates an existing parser and adds a CI step, but no new service to
  deploy or monitor, unlike option B.1
* **Operational Reliability:** the parsing of the test and coverage files is part of the CI run, so
  a failure is visible immediately, and there is no separate schedule that GitHub can disable for
  inactivity

We rejected the other options because:
* **Option A** ran without incident for 18 months, but it leaves DISCO's test metrics dependent on
  an ETE-owned project, repository and service account that no team is responsible for (Team
  Ownership), and relies on a scheduled workflow that can stop silently or be disabled by GitHub
  (Operational Reliability).
* **Option B.1** would have DISCO build and operate a Cloud Run service and Pub/Sub for the data of
  a single team, which is a lot of infrastructure to deploy, monitor and maintain (Maintenance
  Cost).
* **Option C** stops collecting test metrics altogether, so slow suites, flaky tests and coverage
  trends are no longer visible, and the history that has been collected is deleted (Early Detection
  and Diagnosis).

## Pros and Cons of the Options

### A. Status Quo: Fix the Broken Workflow and Keep the Existing Setup

DISCO would diagnose and resolve the failures in the [scheduled workflow][2] and leave everything
else in place.

#### Pros

* This is the least work, since nothing needs to be migrated, built or retired
* The two other teams that use the reporter would also have their dashboards fixed

#### Cons

* DISCO's test metrics continue to depend on an ETE-owned GCP project, repository and service
  account that no team is responsible for, and that may break silently or be wound down without
  notice
* The reporting can stop silently again, as it did in September 2026
* The results are parsed when the scheduled run is triggered, not when the files are uploaded
* The metrics stay in Looker, which is not where the team usually looks at operational data

### B. Take Over Responsibility for DISCO's Test Metrics

In both variants DISCO takes over responsibility for its own test data, and not for the shared
[ecosystem-test-scripts][1] project, which two other teams continue to use. The raw files go to a
DISCO-owned GCS bucket and the parsed data to a DISCO-owned BigQuery dataset. The variants differ in
how much of the ETE design is rebuilt, where parsing runs and how results are visualized.

#### B.1 Migrate the ETE Design to DISCO's Infrastructure and Complete the Project Plan

This option migrates the ETE design to DISCO's infrastructure and completes the [project plan][3]. A
DISCO-owned Cloud Run service is triggered through Pub/Sub when a report file lands in GCS, parses
it and writes to BigQuery, and Looker keeps reading from the dataset.

<div style="background: #fff; padding: 1em; overflow-x: auto;">

```mermaid
%%{init: {"theme": "default"}}%%
flowchart LR
  ci["Quilt CI<br>(push to main)"] -- "uploads JUnit XML +<br>coverage JSON" --> gcs["GCS bucket<br>(DISCO project)"]
  gcs -- "notifies" --> pubsub["Pub/Sub"]
  pubsub -- "triggers" --> run["Cloud Run service<br>(parser)"]
  run -- "reads file" --> gcs
  run -- "parses and loads" --> bq["BigQuery dataset<br>(DISCO project)"]
  looker["Looker dashboard"] -- "reads" --> bq
```

</div>

##### Pros

* Parsing is independent of CI, so reports can be re-parsed and backfilled without a build
* The existing Looker dashboard can be reused with changes to its data source
* Ingestion could accept results from other repositories without changes to their pipelines

##### Cons

* It is a lot of infrastructure for the data of a single team. DISCO would deploy, monitor and
  maintain a Cloud Run service, Pub/Sub topics and subscriptions, a deployment pipeline and a
  service account
* The reporting modules were written to serve several projects and test frameworks, so copying
  them brings that complexity along, when DISCO only needs the formats that Quilt produces
* The metrics stay in Looker, which is not where the team usually looks at operational data

#### B.2 Move DISCO's Artifacts to DISCO's Infrastructure, Simplify the Reporting and Customize Visualization

The raw reports are uploaded to a DISCO-owned GCS bucket. A step in the Quilt `main`
workflow parses the JUnit XML and coverage JSON files and loads test case rows into BigQuery.
Grafana reads the dataset through its BigQuery data source.

<div style="background: #fff; padding: 1em; overflow-x: auto;">

```mermaid
%%{init: {"theme": "default"}}%%
flowchart LR
  ci["Quilt CI<br>(push to main)"] -- "uploads raw JUnit XML +<br>coverage JSON" --> gcs["GCS bucket<br>(DISCO project)"]
  ci -- "parses and loads<br>test case rows" --> bq["BigQuery dataset<br>(DISCO project)"]
  grafana["Grafana dashboard"] -- "reads" --> bq
  gcs -.- note["Note: a bucket lifecycle rule can delete<br>raw files automatically after a set<br>number of days"]
  style note fill:#fff8c5,stroke:#d4a72c,color:#333
```

</div>

##### Pros

* No new service is needed. The parser runs in the existing workflow, using the Python tooling that
  is already set up in CI. Failures are visible and accessible to the team.
* The visualization is built in Grafana, where the team prefers to look
* Results are available soon after a merge to `main`

##### Cons

* It requires some up-front investment from the team to migrate data and create the CI steps and
  Grafana dashboard
* Parsing is coupled to the build. A change to the CI step only applies to future runs unless the
  raw files are re-processed with a backfill script. Similarly, re-runs would need to be accounted
  for.

### C. Abandon Test Metrics

This option removes the upload from the Quilt workflow, retires the dashboards, and cleans up
DISCO's data in the ETE data store. DISCO would rely on the CI results of each pull request and on
the 95% coverage gate that CI already enforces.

#### Pros

* Requires no new work, and no infrastructure for DISCO to own
* Removes the dependency on the ETE project

#### Cons

* Test duration, failure and coverage trends are no longer visible, so slow suites and flaky tests
  would only be noticed when they cause a visible failure
* The history that is already collected would be deleted

## Open Questions

* Is BigQuery an appropriate data store for test data, or does the team have another standard store?
* How long should the raw report files be kept in the GCS bucket before a lifecycle rule deletes
  them?
* Which GCP project should hold the DISCO-owned BigQuery dataset and GCS bucket: `merino-nonprod`,
  `merino-prod`, or a third option?
* Which Grafana instance will the dashboard use?
* Are there other test suites in the Quilt monorepo that should have observable test metrics?

<!-- References -->
[1]: https://github.com/mozilla/ecosystem-test-scripts
[2]: https://github.com/mozilla/ecosystem-test-scripts/blob/main/.github/workflows/scheduled_reporter_run.yml
[3]: https://docs.google.com/document/d/12ALt57EV1IPmurMXlE8H5xQle-gfTsagpn1NHiu2R4k/edit?tab=t.0#heading=h.zcehyebhjk69
