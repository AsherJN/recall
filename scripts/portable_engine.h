/* Engines (Recall 2.0 Preview, REC-153). Recall has two engines, and one Windows environment that
 * either of them runs:
 *   rosetta  every engine before 2.0: Wine built for Intel, so Rosetta translates Wine, Battle.net
 *            and Overwatch alike;
 *   fex      Wine built for Apple silicon, with FEX translating only Battle.net and Overwatch. It
 *            needs no Rosetta.
 * An engine says which it is in its manifest (runtime.json "engine"); one that says nothing is a
 * rosetta engine. The player's choice is state.json's "engine", the kind of the engine in use, and
 * "engine_runtimes" names the installed engine of each kind, so the one not in use stays ready.
 *
 * The environment holds nothing that belongs to one engine except Wine's own system files
 * (windows\system32 and syswow64 are copies of the engine's): the FEX engine names its translator
 * itself, and its Windows user is the folder the rosetta engines made ("crossover"). The system
 * files are the one thing an engine cannot fix for itself. Intel Wine cannot load Apple silicon
 * system files, so after the FEX engine it could not even start the program that updates them
 * ("could not load kernel32.dll", tested December 13); and Overwatch closes at start when a system
 * file it loaded differs from the copy on disk (December 11). So before an engine first runs in the
 * environment, refreshSystemFiles puts its own copy over each of Wine's files already there. The
 * engine's usual update (wineboot, prepare) then adds what is new and updates the registry.
 * switch-engine (portable_setup.m) is that, between the two engines. */
#include <copyfile.h>
static BOOL validEngineKind(id kind) { return [kind isEqual:@"rosetta"] || [kind isEqual:@"fex"]; }
static NSString *engineKind(NSString *engine) {
    static NSMutableDictionary *kinds;
    if(!kinds)kinds=[NSMutableDictionary dictionary];
    NSString *kind=kinds[engine];
    if(!kind) {
        kind=[readJSON(join(engine,@"runtime.json"))[@"engine"] isEqual:@"fex"] ? @"fex" : @"rosetta";
        kinds[engine]=kind;
    }
    return kind;
}
static BOOL fexEngine(NSString *engine) { return [engineKind(engine) isEqual:@"fex"]; }
// Where an engine keeps the Windows files of the environment's system32, and its own Mac libraries.
static NSString *engineWindows(NSString *engine) { return fexEngine(engine) ? @"lib/wine/aarch64-windows" : @"lib/wine/x86_64-windows"; }
static NSString *engineUnix(NSString *engine) { return fexEngine(engine) ? @"lib/wine/aarch64-unix" : @"lib/wine/x86_64-unix"; }
// The program Wine runs Windows programs as: the FEX engine's is an app (it carries the permissions
// the engine needs), a rosetta engine's a plain program.
static NSString *engineLoader(NSString *engine) { return join(engineUnix(engine),fexEngine(engine) ? @"wine.app" : @"wine"); }
// Wine marks its own system files 64 bytes in: real ones and the placeholders of older Wine.
static BOOL wineSystemFile(NSString *path) {
    int fd=open(path.fileSystemRepresentation,O_RDONLY|O_NOFOLLOW);
    if(fd<0)return NO;
    char mark[20]={0};ssize_t count=pread(fd,mark,sizeof(mark),0x40);close(fd);
    return count==(ssize_t)sizeof(mark) && (!memcmp(mark,"Wine builtin DLL",16) || !memcmp(mark,"Wine placeholder DLL",20));
}
static BOOL sameContents(NSString *a, NSString *b) {
    struct stat first,second;
    if(stat(a.fileSystemRepresentation,&first) || stat(b.fileSystemRepresentation,&second) || first.st_size!=second.st_size)return NO;
    NSData *one=[NSData dataWithContentsOfFile:a options:NSDataReadingMappedIfSafe error:nil];
    NSData *other=[NSData dataWithContentsOfFile:b options:NSDataReadingMappedIfSafe error:nil];
    return one && other && [one isEqualToData:other];
}
/* Every system file of Wine's already in the environment becomes ENGINE's own copy. Only files
 * Wine marks as its own are replaced, by a copy renamed into place (a clone where the disk can, so
 * it takes seconds and no room); a file a Windows program put there is left alone, and nothing is
 * added: the engine's update adds what is new. Does nothing before there is an environment. */
static NSDictionary *refreshSystemFiles(NSString *engine) {
    NSString *windows=join(root,@"environment/drive_c/windows");
    NSUInteger replaced=0,kept=0;
    for(NSArray *pair in @[@[engineWindows(engine),@"system32"],@[@"lib/wine/i386-windows",@"syswow64"]]) {
        NSString *source=join(engine,pair[0]),*target=join(windows,pair[1]);
        BOOL directory=NO;
        if(![fm fileExistsAtPath:target isDirectory:&directory] || !directory)continue;
        for(NSString *name in [fm contentsOfDirectoryAtPath:source error:nil]) {
            if(cancelRequested)fail(@"cancelled");
            NSString *file=join(source,name);struct stat st;
            if(lstat(file.fileSystemRepresentation,&st) || !S_ISREG(st.st_mode))continue;
            for(NSString *place in @[join(target,name),join(join(target,@"drivers"),name)]) {
                if(lstat(place.fileSystemRepresentation,&st) || !S_ISREG(st.st_mode) || !wineSystemFile(place))continue;
                if(sameContents(file,place)) {kept++;continue;}
                NSString *part=[place stringByAppendingString:@".recall-part"];
                unlink(part.fileSystemRepresentation);
                if(copyfile(file.fileSystemRepresentation,part.fileSystemRepresentation,NULL,COPYFILE_CLONE) ||
                   rename(part.fileSystemRepresentation,place.fileSystemRepresentation)) {
                    unlink(part.fileSystemRepresentation);fail(@"system_files_failed");
                }
                replaced++;
            }
        }
    }
    return @{@"replaced":@(replaced),@"kept":@(kept)};
}
/* FEX's disk cache (REC-159). With FEX_DISKCACHE (wineEnv), FEX keeps the code it translates in the
 * Windows user's AppData\Local\fex-emu\DiskCache: one file per kind of program in a folder for this
 * Mac and FEX's cache format. Overwatch's held 976 MB after four starts, and the game reached its
 * first picture in 21 to 23 s instead of 30 to 32 s (December 15, 2026). FEX checks each cached
 * block against the program's code, so a stale entry never runs; but it stops adding to a file at
 * 1 GB (its DiskCacheMaxFileSize) and keeps reading it, so after an Overwatch patch a full file
 * would have no room for the new code and starts would drift back to translating it all. A new FEX
 * can also translate differently without changing the cache's format, and its fixes must reach
 * the code the old one cached. So a start with the game closed begins a new cache when the engine
 * or Overwatch's program changed since the last FEX start: one slower start, as after any patch.
 * The cache stays while the player is on the Rosetta engine, ready when they switch back. */
static NSString *gameFolder(void);
static NSString *fexCacheFolder(void) { return join(root,@"environment/drive_c/users/crossover/AppData/Local/fex-emu/DiskCache"); }
static void refreshFexCache(NSString *engine) {
    if(!fexEngine(engine))return;
    NSString *version=state()[@"active_runtime"] ?: @"";
    NSDictionary *program=[fm attributesOfItemAtPath:join(gameFolder(),@"Overwatch.exe") error:nil];
    NSString *key=[NSString stringWithFormat:@"%@ %llu %lld",version,program.fileSize,(long long)program.fileModificationDate.timeIntervalSince1970];
    NSString *previous=state()[@"fex_cache_key"];
    if([key isEqual:previous])return;
    NSString *folder=fexCacheFolder();
    if([fm fileExistsAtPath:folder]) {
        // A FEX already running (Battle.net's update Agent can outlive a session) keeps the files it
        // has open; the game's FEX starts new ones. A folder that can't go is tried again next start.
        if(![fm removeItemAtPath:folder error:nil])return;
        NSString *reason=![previous isKindOfClass:NSString.class] ? @"unknown"
            : [[previous componentsSeparatedByString:@" "].firstObject isEqual:version] ? @"game" : @"engine";
        event(@"fex_cache_reset",@{@"reason":reason});
    }
    NSMutableDictionary *s=state();s[@"fex_cache_key"]=key;writeJSON(s,join(root,@"state.json"));
}
// How much the cache holds, in MB: the run record notes it at each start (portable_runs.h).
static long long fexCacheMB(void) {
    long long bytes=0;NSString *folder=fexCacheFolder();
    NSDirectoryEnumerator *walk=[fm enumeratorAtPath:folder];
    while([walk nextObject])if([walk.fileAttributes.fileType isEqual:NSFileTypeRegular])bytes+=walk.fileAttributes.fileSize;
    return bytes>>20;
}
