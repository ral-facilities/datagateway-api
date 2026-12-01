# Metadata Selector: JSON or XML for ingesting into a new ICAT

The Metadata Selector API builds a new Investigation from selected records of an existing (source) Investigation, so
that the metadata pipeline can ingest it into another ICAT. The same selection can be returned in two formats. This
document compares them and records what was found when ingesting into a new ICAT.

## The two endpoints

Both take the same request and apply the same rules:

- `id` is the source Investigation, and `name`, `visit_id`, `title` and `summary` describe the new one.
- Each list (`samples`, `keywords`, `datasets`, `investigation_users` etc.) holds the IDs of the source Investigation's
  related records to copy. A list that is left out copies every related record of that type, and a supplied list, even
  an empty one, is used as given.
- Every supplied ID must belong to the source Investigation. Checks fail fast: the first problem returns an error
  before any full records are fetched.
- Samples used by the selected Datasets are always added.

| Endpoint | Returns |
|---|---|
| `POST /metadata-selector/investigations` | The new Investigation as one nested JSON document |
| `POST /metadata-selector/investigations/xml` | The new Investigation as an ICAT ingest file, in python-icat's XML dump format |

### JSON

One nested document, using the models generated from the ICAT schema (`build_datagateway_api_model`). Every record has
all of its columns, including its source ID and audit columns. Owned relationships are nested to every level (e.g.
datasets > datafiles > parameters), and each record includes the shared records it refers to (users, parameter types,
instruments, facilities etc.). Back-references to a parent are never included, so the nesting cannot recurse. A shared
record is repeated wherever it is used.

### XML

python-icat's dump format, which `icatingest` and python-icat's dump file reader can load. Every record is written
once and refers to related records by their unique key (e.g. `ref="Facility_name-LILS"`) instead of nesting them. The
file is self-contained: it starts with the shared records the Investigation refers to, followed by the Investigation,
its Samples, Datasets and Datafiles. IDs and audit columns are not included, as the new ICAT assigns its own.

## Comparison

| | XML (ICAT ingest format) | JSON (nested document) |
|---|---|---|
| Loading into ICAT | python-icat handles creation order, matching shared records by unique key and resolving references | The pipeline must implement all of this itself |
| Shared records (users, parameter types etc.) | Written once | Repeated wherever used, so much larger for big investigations |
| Source IDs and audit columns | Not included; records are matched by unique key | Every column, including source IDs |
| Provenance back to the source ICAT | Possible through unique keys, e.g. a Dataset is its source Investigation and name | Direct, through the source IDs |
| Pipeline language | Effectively Python, using python-icat | Any language |
| Tested by ingesting into a new ICAT | Yes, see below | No |

## Ingest testing

A second, empty ICAT 6.2.0 was started next to the test ICAT, and XML from the endpoint was loaded into it with
python-icat's `icatingest`.

1. **Investigation 1 into an empty ICAT: works.** The copy matched the source Investigation exactly: the new name,
   visit ID and title, the source's other fields, all 18 related record types (counts and values, down to 30
   datafiles and their parameters), every datafile column, and 28 parameter types with their permissible string
   values.
2. **A second investigation into the same ICAT: fails.** Two examples were tried, investigation 1 again under a new
   visit ID (shares every related record), and investigation 59 (shares 20 parameter types, 2 dataset types, 9
   datafile formats and the facility). Both failed with every `--duplicate` mode:

   | `--duplicate` | Result |
   |---|---|
   | THROW (default) | `Facility exists with name = 'LILS'` |
   | IGNORE | `Cannot IGNORE duplicate on ParameterType if permissibleStringValues is not empty` |
   | CHECK | `Cannot CHECK duplicate on ParameterType if permissibleStringValues is not empty` |

### Why the second ingest fails

When a record already exists, `icatingest` only skips (IGNORE) or compares (CHECK) it if nothing is nested inside it:

```python
# Allow IGNORE, CHECK, and OVERWRITE only on single objects
for r in obj.InstMRel:
    if getattr(obj, r):
        raise ValueError("Cannot %s duplicate on %s if %s is not empty." ...)
```

The XML endpoint writes each `ParameterType` with its `permissibleStringValues` nested inside it, so the first
parameter type that already exists in the target ICAT stops the ingest.

### Fix

Write each permissible string value as its own top-level `PermissibleStringValue` record, after the parameter types,
referring to its parameter type with `type ref`. Parameter types then have nothing nested, so IGNORE can skip existing
ones, and `PermissibleStringValue` has its own uniqueness constraint (`value, type`), so existing values are skipped
too.

This was prototyped by rewriting the exported files. With it, investigation 1, investigation 1 again and investigation
59 all loaded into the same ICAT with `--duplicate IGNORE`. Every copy matched its source, and no shared record was
duplicated: one facility, and exactly 37 parameter types (the number of distinct types investigations 1 and 59 use
between them), each with its permissible value once.

To apply it in `datagateway_api/metadata_selector_api/ingest_file.py`:

1. In `SHARED_ENTITY_INCLUDES`, change `"ParameterType": ["facility", "permissibleStringValues"]` to
   `"ParameterType": ["facility"]`.
2. Add `"PermissibleStringValue": ["type"]` straight after `ParameterType`.
3. Once the parameter types are fetched, fetch their values with
   `search_records(client, "PermissibleStringValue", "type.id", parameter_type_ids, includes=["type"])`.

The pipeline then needs to load files with duplicates ignored (`--duplicate IGNORE` or `CHECK`), as the target ICAT
will usually already have some of the shared records.

### Other findings

- **`Study` and `DataCollection` are duplicated on every ingest.** They have no uniqueness constraint in the ICAT
  schema, so an existing one cannot be recognised. This affects both formats.
- **Ingest is not transactional.** A failed `icatingest` run leaves behind the records it created before failing.
  The pipeline should validate before ingesting, or be able to clean up after a failure.

## Using python-icat in the pipeline

`icatingest` on its own is not enough for the pipeline. It is a generic loader, and the pipeline also needs to:

- validate the request and claim the datasets so they cannot be sent twice
- rewrite each datafile's `location` to where its file was staged in object storage
- record provenance links back to the source ICAT
- handle existing records, including ones with nested children
- recover from a failed ingest

These are limits of the tool, not of the format. `icatingest` is essentially a loop around python-icat's dump file
reader (`dumpfile.getobjs()`) and `obj.create()`. The pipeline can write its own version of that loop with python-icat
as a library and add the steps above, while still getting the creation order and unique key matching for free.

## Recommendation

- **If the pipeline is written in Python, use the XML format**, loaded with python-icat as a library in the pipeline's
  own loader rather than the `icatingest` command, and apply the fix above.
- **If the pipeline is not in Python, or needs source IDs and audit columns, use JSON**, and the pipeline will
  implement the ingest logic itself.
- **Keep only one format long term**, as maintaining both endpoints doubles the work.

The decision depends on the pipeline team: what language is the pipeline in, and will it use python-icat?
