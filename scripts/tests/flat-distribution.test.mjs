import test from "node:test";
import assert from "node:assert/strict";
import {existsSync, readFileSync} from "node:fs";
import {validateR2Receipt, deletePublishedArtifacts} from "../cleanup-published-artifacts.mjs";

const BASE="https://download.morozhenko.com/dist/rQuickShare/";
const HASH="a".repeat(64), COMMIT="b".repeat(40);
const proof=url=>({url,sha256:HASH,readback_sha256:HASH,size:123,readback_size:123,readback_status:200});
const receipt=()=>({schema:1,product:"rQuickShare",version:"0.9.0",revision:1,commit:COMMIT,base_url:BASE,
  latest:proof(BASE+"latest.json"),artifacts:[{name:"native-package",run_id:51,files:[
    proof(BASE+"linux/rquickshare-native_0.9.0-1_amd64.deb"),
    proof(BASE+"linux/rquickshare-native_0.9.0-1_amd64.deb.sha256")]}]});
const expected=()=>({run:51,commit:COMMIT,version:"0.9.0",revision:1,metadata:"accepted",ids:{"native-package":101,"native-release-manifest":103,"native-signed-apt":104}});
const read=file=>readFileSync(new URL("../../"+file,import.meta.url),"utf8").replace(/\r\n/g,"\n");

test("Given_a_flat_release_When_workflow_is_inspected_Then_tag_signing_readback_and_cleanup_gates_remain",()=>{
  const workflow=read(".github/workflows/native-tag-publish.yml");
  assert.match(workflow,/tags: \["native\/v\*"\]/);
  assert.ok(workflow.includes('git fetch --no-tags origin "refs/tags/$GITHUB_REF_NAME:refs/release-validation/native-tag"'));
  assert.ok(workflow.includes('test "$(git cat-file -t refs/release-validation/native-tag)" = tag'));
  assert.ok(workflow.includes('"$(git rev-parse refs/release-validation/native-tag^{commit})" == "$GITHUB_SHA"'));
  assert.ok(workflow.includes('"$(git rev-parse HEAD)" == "$(git rev-parse origin/master^{commit})"'));
  assert.match(workflow,/git rev-parse origin\/master\^\{commit\}/);
  assert.match(workflow,/environment: apt-release/);
  assert.ok(!workflow.includes('uses: ./.github/workflows/mode-b.yml'), 'release must not invoke pre-release Mode B');
  assert.match(workflow,/--receipt "\$RUNNER_TEMP\/publication-receipt.json"/);
  assert.match(workflow,/needs: \[admission, package, fedora-package, build-gate, sign-apt, publish, github-release\]/);
  assert.match(workflow,/needs: \[admission, package, fedora-package, build-gate\]/);
  assert.match(workflow,/needs: \[admission, package, fedora-package, build-gate, sign-apt\]/);
  assert.match(workflow,/native_signed_transport\.py freeze/);
  assert.match(workflow,/native_signed_transport\.py deliver/);
  assert.match(workflow,/native_release_transport\.py create/);
  assert.match(workflow,/native_release_transport\.py verify/);
  assert.match(workflow,/native_release_metadata\.py/);
  assert.equal((workflow.match(/artifact-ids:/g)||[]).length,9);
  assert.match(workflow,/scripts\/cleanup-published-artifacts.mjs/);
  assert.match(workflow,/retention-days: 1/);
  assert.equal((workflow.match(/^\s+(?:-\s+)?uses:\s+actions\/upload-artifact@/gm)||[]).length,4);
  assert.doesNotMatch(workflow,/name: unsigned-apt/);
  assert.doesNotMatch(workflow,/infra\/native-download|wrangler|pool\/main|dists\/|gh release upload|apt-enrollment/);
  assert.equal(existsSync(new URL("../../infra/native-download",import.meta.url)),false);
  assert.equal(existsSync(new URL("../../.github/workflows/native-download-check.yml",import.meta.url)),false);
  const refresh=read(".github/workflows/native-apt-refresh.yml");
  assert.match(refresh,/rqs-previous\/linux\/\*\.deb/);
  assert.match(refresh,/dist\/rQuickShare\/linux\/InRelease/);
  assert.match(refresh,/--commit "\$RELEASE_COMMIT" --run-id "\$GITHUB_RUN_ID"/);
  assert.ok(refresh.includes('git rev-parse "refs/tags/$TAG^{commit}"'));
  assert.ok(!refresh.includes("git checkout --detach"));
  assert.doesNotMatch(refresh,/^  schedule:/m);
  assert.doesNotMatch(refresh,/snapshots\/|pool\/|dists\//);
});

test("Given_official_Fedora_receipt_When_cleanup_runs_Then_all_four_archives_require_exact_proof",async()=>{
  const full=receipt();
  full.artifacts.push({name:"native-fedora-package",run_id:51,files:
    ["x86_64.rpm","x86_64.rpm.sha256","src.rpm","src.rpm.sha256"].map(
      suffix=>proof(BASE+"linux/rquickshare-native-0.9.0-1.fc45."+suffix))});
  const all=expected();
  all.ids["native-fedora-package"]=105;
  validateR2Receipt(full);
  for (const bad of [receipt(),...full.artifacts[1].files.map((_,index)=>{
    const corrupt=structuredClone(full);corrupt.artifacts[1].files.splice(index,1);return corrupt;
  })]){
    let calls=0;
    await assert.rejects(deletePublishedArtifacts(bad,all,"fixture",async()=>{calls++;throw Error("forbidden");}));
    assert.equal(calls,0);
  }
  let artifacts=Object.entries(all.ids).map(([name,id])=>({name,id,workflow_run:{id:51,head_sha:COMMIT}}));
  const deleted=[];
  const request=async(url,options={})=>{
    if(options.method==="DELETE"){
      const id=Number(url.split("/").pop());deleted.push(id);artifacts=artifacts.filter(x=>x.id!==id);
      return {status:204};
    }
    if (options.method==="GET" && /\/actions\/artifacts\/\d+$/.test(url)) {
      return {status:artifacts.some(item=>item.id===Number(url.split("/").pop()))?200:404};
    }
    return {status:200,json:async()=>({artifacts})};
  };
  assert.equal(await deletePublishedArtifacts(full,all,"fixture",request),4);
  assert.deepEqual(new Set(deleted),new Set(Object.values(all.ids)));
});

test("Given_malformed_receipts_When_cleanup_is_requested_Then_no_GitHub_request_is_made",async()=>{
  validateR2Receipt(receipt());
  const changes=[
    ["missing pointer",r=>delete r.latest],
    ["bad latest hash",r=>r.latest.readback_sha256="f".repeat(64)],
    ["bad latest HTTP",r=>r.latest.readback_status=404],
    ["wrong product",r=>r.product="RepoTicker"],
    ["wrong origin",r=>r.base_url="https://other.invalid/"],
    ["bad commit",r=>r.commit="bad"],
    ["zero revision",r=>r.revision=0],
    ["overflow revision",r=>r.revision=2147483648],
    ["missing sidecar",r=>r.artifacts[0].files.pop()],
    ["duplicate entry",r=>r.artifacts[0].files[1]=r.artifacts[0].files[0]],
    ["foreign artifact",r=>r.artifacts[0].name="other-package"],
    ["foreign file",r=>r.artifacts[0].files[0].url=BASE+"windows/setup.exe"],
    ["bad readback",r=>r.artifacts[0].files[0].readback_size--],
    ["bad hash",r=>r.artifacts[0].files[0].readback_sha256="f".repeat(64)],
    ["zero run",r=>r.artifacts[0].run_id=0],
    ...["?query","#fragment",".zip"].map(suffix=>[suffix,r=>r.artifacts[0].files[0].url+=suffix]),
    ["traversal",r=>r.artifacts[0].files[0].url=r.artifacts[0].files[0].url.replace("/linux/","/linux/../")],
    ["foreign version",r=>r.artifacts[0].files[0].url=r.artifacts[0].files[0].url.replace("0.9.0-1","0.9.1-1")],
  ];
  for(const [label,change] of changes){
    const bad=receipt();change(bad);let calls=0;
    await assert.rejects(deletePublishedArtifacts(bad,expected(),"fixture",async()=>{calls++;throw Error("network forbidden");}),undefined,label);
    assert.equal(calls,0,label);
  }
});

test("Given_verified_receipt_When_cleanup_runs_Then_only_exact_source_archive_is_deleted_and_confirmed",async()=>{
  let artifacts=[{id:101,name:"native-package",workflow_run:{id:51,head_sha:COMMIT}},
    {id:102,name:"other-build",workflow_run:{id:51,head_sha:COMMIT}},
    {id:103,name:"native-release-manifest",workflow_run:{id:51,head_sha:COMMIT}},
    {id:104,name:"native-signed-apt",workflow_run:{id:51,head_sha:COMMIT}}];
  const deleted=[];
  const request=async(url,options={})=>{
    assert.ok(url.startsWith("https://api.github.com/repos/morozhenko-apps/rquickshare/"));
    if(options.method==="DELETE"){
      const id=Number(url.match(/\/artifacts\/(\d+)$/)[1]);deleted.push(id);
      artifacts=artifacts.filter(item=>item.id!==id);return {status:204};
    }
    if (options.method==="GET" && /\/actions\/artifacts\/\d+$/.test(url)) {
      return {status:artifacts.some(item=>item.id===Number(url.split("/").pop()))?200:404};
    }
    return {status:200,json:async()=>({artifacts})};
  };
  assert.equal(await deletePublishedArtifacts(receipt(),expected(),"fixture",request),3);
  assert.deepEqual(deleted,[101,103,104]);
  assert.equal(artifacts[0].name,"other-build");
  assert.equal(await deletePublishedArtifacts(receipt(),expected(),"fixture",request),0);
});

test("Given_foreign_ambiguous_or_failed_GitHub_state_When_cleanup_runs_Then_it_fails_closed",async()=>{
  const original={id:101,name:"native-package",workflow_run:{id:51,head_sha:COMMIT}};
  for(const [label,entries,status] of [
    ["foreign commit",[{...original,workflow_run:{id:51,head_sha:"f".repeat(40)}}],200],
    ["foreign run",[{...original,workflow_run:{id:52,head_sha:COMMIT}}],200],
    ["duplicate",[original,{...original,id:102}],200],
    ["invalid id",[{...original,id:0}],200],
    ["forbidden listing",[],403],
    ["malformed listing",null,200],
  ]){
    let deletes=0;
    await assert.rejects(deletePublishedArtifacts(receipt(),expected(),"fixture",async(_url,options={})=>{
      if(options.method==="DELETE")deletes++;
      return {status,json:async()=>({artifacts:entries})};
    }),undefined,label);
    assert.equal(deletes,0,label);
  }
  for(const mode of ["delete-fails","still-listed"]){
    await assert.rejects(deletePublishedArtifacts(receipt(),expected(),"fixture",async(_url,options={})=>{
      if(options.method==="DELETE")return {status:mode==="delete-fails"?503:204};
      if(options.method==="GET" && !_url.endsWith("/101"))return {status:404};
      return {status:200,json:async()=>({artifacts:[original]})};
    }),mode==="delete-fails"?/cleanup failed/:/absence not confirmed/);
  }
  let calls=0;
  await assert.rejects(deletePublishedArtifacts(receipt(),expected(),"",async()=>{calls++;}),/Missing Actions-write/);
  assert.equal(calls,0);
});

test("Exact cleanup requires both destination acceptance and matching manifest identity",async()=>{
  const listing=[
    {id:101,name:"native-package",workflow_run:{id:51,head_sha:COMMIT}},
    {id:999,name:"native-release-manifest",workflow_run:{id:51,head_sha:COMMIT}}
  ];
  let calls=0, deletes=0;
  const request=async(_url,options={})=>{
    calls++;
    if(options.method==="DELETE") deletes++;
    return {status:200,json:async()=>({artifacts:listing})};
  };
  await assert.rejects(deletePublishedArtifacts(receipt(),{...expected(),metadata:"pending"},"fixture",request),/authority/);
  assert.equal(calls,0);
  await assert.rejects(deletePublishedArtifacts(receipt(),expected(),"fixture",request),/different build/);
  assert.equal(deletes,0);
});

test("Given_stale_run_listing_When_exact_ID_is_absent_Then_cleanup_succeeds_without_duplicate_deletion",async()=>{
  const listing=Object.entries(expected().ids).map(([name,id])=>({name,id,workflow_run:{id:51,head_sha:COMMIT}}));
  const calls=[];
  const request=async(url,options={})=>{
    if(url.includes("/actions/runs/")){
      calls.push("LIST");
      return {status:200,json:async()=>({artifacts:listing})};
    }
    assert.equal(options.redirect,"error");
    const id=Number(url.split("/").pop());
    calls.push(options.method+":"+id);
    return {status:options.method==="DELETE"?204:404};
  };
  assert.equal(await deletePublishedArtifacts(receipt(),expected(),"fixture",request),3);
  assert.deepEqual(calls,["LIST","DELETE:101","GET:101","DELETE:103","GET:103","DELETE:104","GET:104","LIST"]);
});

test("Given_unconfirmed_exact_readback_When_cleanup_runs_Then_it_fails_without_repeating_DELETE",async()=>{
  const original={id:101,name:"native-package",workflow_run:{id:51,head_sha:COMMIT}};
  for(const status of [200,403,429,500]){
    const calls=[];
    await assert.rejects(deletePublishedArtifacts(receipt(),expected(),"fixture",async(url,options={})=>{
      if(url.includes("/actions/runs/")){
        calls.push("LIST");
        return {status:200,json:async()=>({artifacts:[original]})};
      }
      calls.push(options.method+":"+url.split("/").pop());
      if(options.method==="GET" && !url.endsWith("/101"))return {status:404};
      return {status:options.method==="DELETE"?204:status};
    }),/absence not confirmed/);
    assert.deepEqual(calls,["LIST","GET:103","GET:104","DELETE:101","GET:101"],String(status));
  }
});

test("Given_a_concurrent_deletion_When_DELETE_and_exact_GET_return_404_Then_cleanup_is_idempotent",async()=>{
  const original={id:101,name:"native-package",workflow_run:{id:51,head_sha:COMMIT}};
  const calls=[];
  const request=async(url,options={})=>{
    if(url.includes("/actions/runs/")){
      calls.push("LIST");
      return {status:200,json:async()=>({artifacts:[original]})};
    }
    calls.push(options.method+":"+url.split("/").pop());
    return {status:404};
  };
  assert.equal(await deletePublishedArtifacts(receipt(),expected(),"fixture",request),0);
  assert.deepEqual(calls,["LIST","GET:103","GET:104","DELETE:101","GET:101","LIST"]);
});

test("Given_confirmed_absence_When_final_listing_has_mismatched_target_Then_cleanup_fails_closed",async()=>{
  const original={id:101,name:"native-package",workflow_run:{id:51,head_sha:COMMIT}};
  for(const [final,error] of [
    [[{...original,id:999}],/different build/],
    [[{...original,name:"other-build"}],/different build/],
    [[{...original,workflow_run:{id:52,head_sha:COMMIT}}],/different build/],
    [[{...original,workflow_run:{id:51,head_sha:"f".repeat(40)}}],/different build/],
    [[original,original],/Ambiguous/],
  ]){
    const calls=[];
    let lists=0;
    await assert.rejects(deletePublishedArtifacts(receipt(),expected(),"fixture",async(url,options={})=>{
      if(url.includes("/actions/runs/")){
        calls.push("LIST");
        return {status:200,json:async()=>({artifacts:++lists===1?[original]:final})};
      }
      calls.push(options.method+":"+url.split("/").pop());
      return {status:options.method==="DELETE"?204:404};
    }),error);
    assert.deepEqual(calls,["LIST","GET:103","GET:104","DELETE:101","GET:101","LIST"]);
  }
});

test("Given_missing_frozen_ID_When_exact_readback_cannot_confirm_absence_Then_no_DELETE_is_made",async()=>{
  const original={id:101,name:"native-package",workflow_run:{id:51,head_sha:COMMIT}};
  for(const status of [200,403,429,500]){
    const calls=[];
    await assert.rejects(deletePublishedArtifacts(receipt(),expected(),"fixture",async(url,options={})=>{
      if(url.includes("/actions/runs/")){
        calls.push("LIST");
        return {status:200,json:async()=>({artifacts:[original]})};
      }
      calls.push(options.method+":"+url.split("/").pop());
      return {status};
    }),/missing from listing without confirmed absence/);
    assert.deepEqual(calls,["LIST","GET:103"]);
  }
});

test("Given_initially_omitted_IDs_are_independently_absent_When_stale_final_rows_appear_Then_cleanup_succeeds",async()=>{
  const listing=Object.entries(expected().ids).map(([name,id])=>({name,id,workflow_run:{id:51,head_sha:COMMIT}}));
  const calls=[];
  let lists=0;
  const request=async(url,options={})=>{
    if(url.includes("/actions/runs/")){
      calls.push("LIST");
      return {status:200,json:async()=>({artifacts:++lists===1?[listing[0]]:listing})};
    }
    calls.push(options.method+":"+url.split("/").pop());
    return {status:options.method==="DELETE"?204:404};
  };
  assert.equal(await deletePublishedArtifacts(receipt(),expected(),"fixture",request),1);
  assert.deepEqual(calls,["LIST","GET:103","GET:104","DELETE:101","GET:101","LIST"]);
});
