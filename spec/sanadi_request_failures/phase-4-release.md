# Phase 4: release and deploy

## Steps

1. Full test run of the app on `afif.akwad.qa`. Record the results, and the tests that already
   failed before this branch.
2. Push `fix/sanadi-request-failures`, open one PR to `master` (`akwadqa/afif`), with the diff
   checked to contain only this fix.
3. After review and merge, the release workflow tags the version.
4. Production (`/home/akwad/afif-bench`): database backup, pull the release, `bench restart`.
   No migrate is needed (no DocType or patch change); run it if the release contains other changes.
5. After the deploy:
   - Check the running code has the change (the web server preloads the code).
   - Watch Error Log for `SanadiRequestError` during the first days of use.
   - Tell the team that a Sanadi failure now stops the approval with a message, and that they
     retry once Sanadi is back.

## Done when

The fix runs in production and the team knows the new behaviour.
