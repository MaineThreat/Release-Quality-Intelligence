# DevPlat CLI examples

These examples are executed by `plat-qa docs` against a fresh server on every CI run, so the documentation cannot
drift from the product. Project IDs are shown as `prj_<id>`.

Create a project. Tier defaults to `free`:

```console
$ plat projects create web-app --region us-east --description "Public website"
ID            NAME     REGION   TIER  DESCRIPTION
prj_<id>  web-app  us-east  free  Public website
```

Upgrade it to `pro`:

```console
$ plat projects update @web-app --tier pro
ID            NAME     REGION   TIER  DESCRIPTION
prj_<id>  web-app  us-east  pro   Public website
```

A second project, then the list (newest first):

```console
$ plat projects create billing --region eu-west
ID            NAME     REGION   TIER  DESCRIPTION
prj_<id>  billing  eu-west  free

$ plat projects list
ID            NAME     REGION   TIER  DESCRIPTION
prj_<id>  billing  eu-west  free
prj_<id>  web-app  us-east  pro   Public website
```

Errors print the same message the API, Console, MCP server and Terraform provider show, and exit with status 1:

```console
$ plat projects create Web_App --region us-east
Error: Name must be 3-40 characters of lowercase letters, digits and hyphens, starting with a letter.

$ plat projects create billing --region us-east
Error: A project with that name already exists. Choose a different name.
```

Machine-readable output:

```console
$ plat --output json projects get @billing
{
  "id": "prj_<id>",
  "name": "billing",
  "region": "eu-west",
  "tier": "free",
  "description": null,
  "created_at": "<timestamp>"
}
```

Delete:

```console
$ plat projects delete @billing
Deleted prj_<id>
```
