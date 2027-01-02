# Design decisions

The choices that shape SpecDiff, what was not chosen, and what each one costs. [How it works](architecture.md) describes the result.

## 1. Rules first, and a model only for what they cannot prove

Numbers, units, dates, obligation words and permissions are compared by code. A model is asked only about what is left, and only if a person wants that.

- **Instead of:** sending both documents to a model and asking what changed.
- **Why:** rules are free, take milliseconds, give the same answer each time and can show their reason. In the published tests they never called a real change harmless.
- **Cost:** rules alone name fewer changes, 73% against 98% in whole documents. The rest is shown as a question. There are also many rules to maintain.

## 2. No quote, no claim

A model must quote the document or name the line. The server looks for the quote, and if one is missing, the whole answer is thrown away.

- **Instead of:** showing the answer with a confidence value.
- **Why:** a model can be wrong and sure at the same time. Whether a text is in a document can be checked.
- **Cost:** some useful answers are lost. A real quote can still be understood wrongly, so an answer is always marked as from AI.

## 3. A requirement's number is not its identity

Requirements are paired across versions by their words, amounts, place and number together, and the best pairing of the whole document is chosen.

- **Instead of:** joining both versions by `SEC-017`.
- **Why:** numbers are changed and used again. Matching by number alone reached an F1 of 0.256 on documents where that happens, and this way reached 0.949.
- **Cost:** a close call can be wrong. It is marked as unsure.

## 4. Versions never change, and links belong to versions

A document, a requirement and a file are stored as they were. A decision belongs to one version of each. The database refuses updates.

- **Instead of:** one row for each requirement that is updated.
- **Why:** otherwise a decision about the old text would silently count for the new one.
- **Cost:** more rows, and people are asked again after a change.

## 5. PostgreSQL for everything

Versions, text search, vectors, waiting jobs and the record of model calls are in one database.

- **Instead of:** a vector database, a search server and a message queue beside it.
- **Why:** one transaction covers what belongs together. A message from GitHub and its jobs are saved both or not at all. There is one system to run and back up.
- **Cost:** it will not grow as far as special systems. At this size that does not matter.

## 6. One application with two programs

The API and the worker are made of the same code. Inside, modules have borders: what compares texts knows no database, and what reads documents cannot write to GitHub.

- **Instead of:** services that talk over the network, or a framework for agents.
- **Why:** the borders that matter here are about trust, not about scaling.
- **Cost:** both programs are updated together.

## 7. Jobs are held for a limited time

A worker holds a job for one minute and renews that. If it dies, another one takes over. A worker that lost its job can no longer save anything about it.

- **Instead of:** doing long work inside the request, or trusting that no program ever stops.
- **Why:** tests stop a real worker in the middle of a call, and nothing is lost.
- **Cost:** work can begin twice, so each kind of job must be harmless if it runs again.

## 8. One approval, one issue

GitHub has no protection against repeated requests. So SpecDiff saves that it is about to ask, puts a hidden mark into the issue, and looks for the mark before it tries again. If it cannot tell, it stops and says so.

- **Instead of:** trying again after an error.
- **Why:** if the answer is lost, the issue may exist. Trying again gave exactly one issue in 12 of 30 cases with failures, and this way in all 30.
- **Cost:** sometimes a person must look. If a computer sleeps at exactly the wrong moment, a second issue is still possible.

## 9. What reads cannot write

The part that reads documents and code, and the part that asks a model, have no access to writing. The part that writes gets only the approved text, and its token can only work with issues of one repository.

- **Instead of:** an agent with tools that is told to be careful.
- **Why:** text in a document can try to give a model orders. It cannot use rights that are not there.
- **Cost:** a person must approve every issue.

## 10. Tenants are kept apart twice

Each query asks only for rows of its tenant, and PostgreSQL refuses all others to the role that the program uses.

- **Instead of:** relying on the queries alone.
- **Why:** one forgotten condition would be a leak.
- **Cost:** every new table needs a policy and a row in the test that tries to cross the border.

## 11. Publish the results that look bad too

Each method is measured against a simpler one, on examples that were not used to build it. Where the simple one wins, that is in the table.

- **Instead of:** showing only the best numbers.
- **Why:** on the public dataset EBT, the search is no better than plain text search. Someone who wants to use SpecDiff must know that.
- **Cost:** some older sets were measured again after a fix, and their reports say so. Once the misses of a set were read or a decision was based on it, it is used up, and new examples must be written.
