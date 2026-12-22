/* clone-installation (Recall 2.0 Preview, QA builds): a second data folder that shares every
 * byte with this one until either of them changes (APFS clones). A test build can then run the
 * player's own game, sign-in, settings and prepared shaders, and leave the installation as it is.
 *
 *   clone-installation --root <installation> --to <copy> [--replace 1] [--seed-runtimes <folder>]
 *
 * The installation is read and never changed: nothing in it is closed, stopped or rewritten
 * (the worker holds its setup lock and writes its own query log under logs/, as every status
 * check does). The copy is refused while Battle.net, Overwatch, a Wine session, a monitor or a
 * shader preparation runs there: files that are being written must not be copied.
 *
 * Every file is cloned with clonefile(2), which fails where the bytes cannot be shared, so
 * nothing is ever copied the long way: the copy must be on the installation's own volume, and
 * that volume must be APFS. Links are cloned as links, never followed (Wine's z: drive is a link
 * to /). Left out: logs, runs, tmp, pipeline-staging, the controller check, the records of
 * shortcuts a session borrowed, lock files and the records of helpers that ran. The copy starts
 * with no session of its own.
 *
 * The copy carries a tag (.recall-installation-copy). --replace 1 replaces an earlier copy, and
 * only ever a folder with that tag, refused while anything runs in it: the new copy is made
 * beside it, the two are swapped, and the old one is removed. Without --replace an existing
 * copy is refused. One folder above the copy may be new; never more than one.
 *
 * --seed-runtimes: a folder of unpacked engines (<version>/runtime.json). Each is cloned into
 * the copy's runtimes unless that version is there already, then checked against its own file
 * list like any installed engine, so the app's install step finds it present and does not
 * unpack its archive. One that is on another volume or fails its check is left out. A seeded
 * engine of the kind that is not in use is recorded as that kind's engine in the copy
 * (engine_runtimes), so an engine update does not clear it away before the player switches.
 *
 * Events: clone_progress {copied, total, name} before each top-level item and once at the end,
 * clone_seed_skipped {version, code}, installation_cloned {root, seeded, files, seconds,
 * replaced}. clone_problem {file, errno} names the file a failure stopped at. */
#include <sys/clonefile.h>

static const char *const cloneTag=".recall-installation-copy";
// A copy still being made, which this worker may remove.
static const char *const cloneStagingTag=".recall-installation-copying";
static uint64_t cloneFiles;

static void cloneProblem(const char *relative, int code) {
    if(cancelRequested)fail(@"cancelled");
    event(@"clone_problem",@{@"file":movePath(relative),@"errno":@(code)});
    if(code==ENOTSUP || code==EXDEV)fail(@"clone_unsupported");
    if(code==ENOSPC || code==EDQUOT)fail(@"insufficient_disk_space");
    fail(@"clone_failed");
}
/* What a copy of an installation leaves out. LEVEL counts from the data folder: 1 is an item in
 * it. RELATIVE is the item's path inside the data folder. */
static BOOL cloneLeftOut(const char *relative, const char *name, int level) {
    static const char *const sessions[]={"logs","runs","tmp","pipeline-staging","controller-check","shortcuts-taken",NULL};
    size_t length=strlen(name);
    if(!strcmp(name,".DS_Store"))return YES;
    if(level==1) {
        for(int i=0;sessions[i];i++)if(!strcmp(name,sessions[i]))return YES;
        if(!strcmp(name,cloneTag) || !strcmp(name,cloneStagingTag) || !strcmp(name,moveTag))return YES;
        if(length>5 && !strcmp(name+length-5,".lock"))return YES;
    }
    // Which helpers ran in the installation, by process: none of them runs in the copy.
    if(level==2 && !strncmp(relative,"cache/",6) && length>4 && !strcmp(name+length-4,".pid"))return YES;
    return NO;
}
/* TOP (a file, a link or a folder) cloned to COPY. Folders are made and everything in them is
 * cloned; nothing is copied byte by byte. RELATIVE is TOP's path for messages and, with FILTER,
 * its path inside the data folder (see cloneLeftOut). */
static void cloneTree(NSString *top, NSString *copy, NSString *relative, BOOL filter) {
    struct stat st;
    const char *named=relative.fileSystemRepresentation;
    if(lstat(top.fileSystemRepresentation,&st))cloneProblem(named,errno);
    if(!S_ISDIR(st.st_mode)) {
        if(!S_ISREG(st.st_mode) && !S_ISLNK(st.st_mode))return;
        if(clonefile(top.fileSystemRepresentation,copy.fileSystemRepresentation,CLONE_NOFOLLOW))cloneProblem(named,errno);
        cloneFiles++;
        return;
    }
    char *source=strdup(top.fileSystemRepresentation),*target=strdup(copy.fileSystemRepresentation),*prefix=strdup(named);
    char *paths[]={source,NULL};
    size_t skip=strlen(source)+1;
    FTS *walk=fts_open(paths,FTS_PHYSICAL|FTS_NOCHDIR|FTS_XDEV,NULL);
    if(!walk) {int code=errno;free(source);free(target);free(prefix);cloneProblem(named,code);}
    @try {
        while(YES) {
            errno=0;
            FTSENT *entry=fts_read(walk);
            if(!entry) {if(errno)cloneProblem(named,errno);break;}
            if(cancelRequested)fail(@"cancelled");
            char inside[PATH_MAX*2],made[PATH_MAX*2];
            const char *below=entry->fts_level ? entry->fts_path+skip : "";
            snprintf(inside,sizeof(inside),"%s%s%s",prefix,*below ? "/" : "",below);
            snprintf(made,sizeof(made),"%s%s%s",target,*below ? "/" : "",below);
            if(entry->fts_info==FTS_DNR || entry->fts_info==FTS_ERR || entry->fts_info==FTS_NS)cloneProblem(inside,entry->fts_errno);
            if(filter && entry->fts_level && cloneLeftOut(inside,entry->fts_name,entry->fts_level+1)) {
                if(entry->fts_info==FTS_D)fts_set(walk,entry,FTS_SKIP);
                continue;
            }
            // A folder is made open to this user while it fills and gets its own mode afterwards.
            if(entry->fts_info==FTS_D) {if(mkdir(made,0700))cloneProblem(inside,errno);}
            else if(entry->fts_info==FTS_DP) {if(chmod(made,entry->fts_statp->st_mode&07777))cloneProblem(inside,errno);}
            else if(entry->fts_info==FTS_F || entry->fts_info==FTS_SL || entry->fts_info==FTS_SLNONE) {
                if(clonefile(entry->fts_path,made,CLONE_NOFOLLOW))cloneProblem(inside,errno);
                cloneFiles++;
            }
        }
    } @finally { fts_close(walk);free(source);free(target);free(prefix); }
}
/* Whether anything runs in the data folder ROOT names: a monitor or a shader preparation (both
 * hold the monitor's lock for as long as they run), a Wine session, Battle.net or Overwatch. */
static BOOL installationRunning(void) {
    int monitor=open(join(root,@"launch-monitor.lock").fileSystemRepresentation,O_RDWR|O_NOFOLLOW);
    if(monitor>=0) {
        BOOL held=flock(monitor,LOCK_EX|LOCK_NB)!=0;
        if(!held)flock(monitor,LOCK_UN);
        close(monitor);
        if(held)return YES;
    }
    NSString *active=state()[@"active_runtime"];
    if(!matches(active,@"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$") || ![fm fileExistsAtPath:join(join(join(root,@"runtimes"),active),@"runtime.json")] ||
       ![fm fileExistsAtPath:join(root,@"environment")])return NO;
    if(busy(runtime()))return YES;
    // What the list of processes remembers belongs to one data folder.
    [membershipCache removeAllObjects];
    BOOL running=sessionProcesses().count>0;
    [membershipCache removeAllObjects];
    return running;
}
static void cloneInstallation(NSString *requested, BOOL replace, NSString *seeds) {
    NSString *destination=moveDestination(requested);
    if([destination isEqual:root] || [destination hasPrefix:[root stringByAppendingString:@"/"]] ||
       [root hasPrefix:[destination stringByAppendingString:@"/"]])fail(@"clone_target_inside_source");
    if(![fm fileExistsAtPath:join(root,@"state.json")] || ![fm fileExistsAtPath:join(root,@"environment")])fail(@"clone_source_missing");
    NSString *parent=[destination stringByDeletingLastPathComponent];
    BOOL directory=NO,madeParent=NO;
    if(![fm fileExistsAtPath:parent]) {
        NSString *above=[parent stringByDeletingLastPathComponent];
        if(!([fm fileExistsAtPath:above isDirectory:&directory] && directory))fail(@"clone_target_unavailable");
        struct stat upper,source;
        // Not made on another volume, where the copy would be refused and the folder left behind.
        if(stat(above.fileSystemRepresentation,&upper) || lstat(root.fileSystemRepresentation,&source) || upper.st_dev!=source.st_dev)fail(@"clone_not_same_volume");
        if(mkdir(parent.fileSystemRepresentation,0700))fail(@"clone_target_unavailable");
        madeParent=YES;
    }
    @try {
        if(!([fm fileExistsAtPath:parent isDirectory:&directory] && directory))fail(@"clone_target_unavailable");
        struct stat from,to,there;
        struct statfs volume;
        if(lstat(root.fileSystemRepresentation,&from) || stat(parent.fileSystemRepresentation,&to))fail(@"clone_target_unavailable");
        if(from.st_dev!=to.st_dev)fail(@"clone_not_same_volume");
        if(statfs(root.fileSystemRepresentation,&volume) || strcmp(volume.f_fstypename,"apfs"))fail(@"clone_unsupported");
        // Clones share their bytes; the room is for the folders and the records of the files.
        if(freeBytes()<(512ULL<<20))fail(@"insufficient_disk_space");
        NSString *staging=[destination stringByAppendingString:@".copying"],*old=[destination stringByAppendingString:@".replaced"];
        BOOL exists=!lstat(destination.fileSystemRepresentation,&there);
        if(exists) {
            if(!S_ISDIR(there.st_mode) || ![fm fileExistsAtPath:join(destination,@(cloneTag))])fail(@"clone_target_not_a_copy");
            if(!replace)fail(@"clone_target_exists");
        }
        if(installationRunning())fail(@"session_running");
        if(exists) {
            // Nothing may run in the copy that is about to go, and no worker may be setting it up.
            NSString *source=root;
            BOOL running=NO;
            int other=open(join(destination,@"setup.lock").fileSystemRepresentation,O_RDWR|O_NOFOLLOW);
            if(other>=0) {
                running=flock(other,LOCK_EX|LOCK_NB)!=0;
                if(!running)flock(other,LOCK_UN);
                close(other);
            }
            if(!running) {
                root=destination;
                @try { mkdirs(join(root,@"logs"));running=installationRunning(); } @finally { root=source; }
            }
            if(running)fail(@"clone_target_running");
        }
        // What an earlier run left: a copy it had not finished, or an old one it had not yet
        // removed. Only ever folders with this worker's tags.
        for(NSString *leftover in @[staging,old]) {
            if(lstat(leftover.fileSystemRepresentation,&there))continue;
            BOOL ours=S_ISDIR(there.st_mode) && ([fm fileExistsAtPath:join(leftover,@(cloneStagingTag))] || [fm fileExistsAtPath:join(leftover,@(cloneTag))]);
            if(!ours || ![fm removeItemAtPath:leftover error:nil])fail(@"clone_target_in_use");
        }
        NSDate *started=[NSDate date];
        NSMutableArray *seeded=[NSMutableArray array];
        cloneFiles=0;
        if(mkdir(staging.fileSystemRepresentation,0700))cloneProblem("",errno);
        @try {
            if(![[NSData data] writeToFile:join(staging,@(cloneStagingTag)) atomically:NO])cloneProblem(cloneStagingTag,errno);
            NSMutableArray *wanted=[NSMutableArray array];
            for(NSString *name in [[fm contentsOfDirectoryAtPath:root error:nil] sortedArrayUsingSelector:@selector(compare:)])
                if(!cloneLeftOut(name.fileSystemRepresentation,name.fileSystemRepresentation,1))[wanted addObject:name];
            NSUInteger done=0;
            for(NSString *name in wanted) {
                if(cancelRequested)fail(@"cancelled");
                event(@"clone_progress",@{@"copied":@(done),@"total":@(wanted.count),@"name":name});
                cloneTree(join(root,name),join(staging,name),name,YES);
                done++;
            }
            event(@"clone_progress",@{@"copied":@(done),@"total":@(wanted.count),@"name":@""});
            // The copy's own record: the installation's last session is not in it.
            NSMutableDictionary *record=[readJSON(join(staging,@"state.json")) mutableCopy];
            [record removeObjectForKey:@"log_session"];
            NSString *active=record[@"active_runtime"];
            NSString *activeFolder=matches(active,@"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$") ? join(join(staging,@"runtimes"),active) : nil;
            NSString *inUse=activeFolder && [fm fileExistsAtPath:join(activeFolder,@"runtime.json")] ? engineKind(activeFolder) : record[@"engine"];
            NSMutableDictionary *kinds=[record[@"engine_runtimes"] isKindOfClass:NSDictionary.class] ? [record[@"engine_runtimes"] mutableCopy] : [NSMutableDictionary dictionary];
            NSString *folder=seeds.length ? [[seeds stringByStandardizingPath] stringByResolvingSymlinksInPath] : nil;
            for(NSString *version in folder ? [[fm contentsOfDirectoryAtPath:folder error:nil] sortedArrayUsingSelector:@selector(compare:)] : @[]) {
                NSString *engine=join(folder,version),*target=join(join(staging,@"runtimes"),version);
                struct stat seed;
                if(!matches(version,@"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$") || lstat(engine.fileSystemRepresentation,&seed) || !S_ISDIR(seed.st_mode) ||
                   ![fm fileExistsAtPath:join(engine,@"runtime.json")] || [fm fileExistsAtPath:target])continue;
                if(seed.st_dev!=from.st_dev) {event(@"clone_seed_skipped",@{@"version":version,@"code":@"clone_not_same_volume"});continue;}
                mkdirs(join(staging,@"runtimes"));
                @try {
                    cloneTree(engine,target,join(@"runtimes",version),NO);
                    verifyRuntime(target,version);
                    [seeded addObject:version];
                    // An engine of the kind not in use takes that kind's place in the copy's record:
                    // the next engine update then keeps it (pruneRuntimes), and a switch to it finds
                    // it there. The kind in use is left to the app's own update, which finds its engine.
                    if(![engineKind(target) isEqual:inUse])kinds[engineKind(target)]=version;
                } @catch(NSException *problem) {
                    if(cancelRequested || ![problem.name isEqual:@"SetupError"])@throw;
                    [fm removeItemAtPath:target error:nil];
                    event(@"clone_seed_skipped",@{@"version":version,@"code":problem.reason ?: @"clone_failed"});
                }
            }
            if(kinds.count)record[@"engine_runtimes"]=kinds;
            writeJSON(record,join(staging,@"state.json"));
            writeJSON(@{@"schema":@1,@"from":root,@"made":isoTime([NSDate date])},join(staging,@(cloneTag)));
            unlink(join(staging,@(cloneStagingTag)).fileSystemRepresentation);
            if(exists && rename(destination.fileSystemRepresentation,old.fileSystemRepresentation))cloneProblem("",errno);
            if(rename(staging.fileSystemRepresentation,destination.fileSystemRepresentation)) {
                int code=errno;
                if(exists)rename(old.fileSystemRepresentation,destination.fileSystemRepresentation);
                cloneProblem("",code);
            }
        } @catch(NSException *problem) {
            [fm removeItemAtPath:staging error:nil];
            @throw;
        }
        // The copy is in place; the one it replaced goes. One that will not go is removed by the next copy.
        if(exists)[fm removeItemAtPath:old error:nil];
        madeParent=NO;
        event(@"installation_cloned",@{@"root":destination,@"seeded":seeded,@"files":@(cloneFiles),@"replaced":@(exists),
                                       @"seconds":@(round(-started.timeIntervalSinceNow*10)/10)});
    } @finally {
        // A folder made for a copy that was then refused is not left behind (rmdir takes only an empty one).
        if(madeParent)rmdir(parent.fileSystemRepresentation);
    }
}
