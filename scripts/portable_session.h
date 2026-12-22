/* Exact engine/prefix process membership. No command lines or environments.
 * The accepted Python closer's identity checks, ported to native Foundation. */
static NSString *capture(NSString *exe, NSArray *args, NSString *locale) {
    NSString *log=[NSString stringWithFormat:@"session-query-%d.log",getpid()],*path=join(join(root,@"logs"),log);
    @try {
        NSTask *p=task(exe,args,@{@"PATH":@"/usr/bin:/bin:/usr/sbin:/sbin",@"LC_ALL":locale},log);
        if(waitTask(p,5))return nil;
        if([[fm attributesOfItemAtPath:path error:nil][NSFileSize] unsignedLongLongValue]>(4ULL<<20))return nil;
        return [NSString stringWithContentsOfFile:path encoding:NSUTF8StringEncoding error:nil];
    } @finally {
        // Raw process inventory never becomes a retained support record, even on cancellation.
        [fm removeItemAtPath:path error:nil];
    }
}
static NSMutableSet<NSString *> *membershipCache;
static BOOL sessionMember(NSString *pid, NSString *start, NSString *engine, NSString *prefix) {
    NSString *identity=[NSString stringWithFormat:@"%@|%@",pid,start];
    if([membershipCache containsObject:identity])return YES;
    // In the C locale lsof escapes even printable non-ASCII bytes. Then neither path
    // matches a folder like Café and the blank installer client survives (REC-68).
    NSString *mapped=capture(@"/usr/sbin/lsof",@[@"-a",@"-p",pid,@"-d",@"txt",@"-Fn"],@"en_US.UTF-8");
    if(!mapped) { if(kill(pid.intValue,0)==0)fail(@"session_membership_unknown");return NO; }
    BOOL hasEngine=NO,hasPrefix=NO;
    for(NSString *file in [mapped componentsSeparatedByString:@"\n"]) {
        if(![file hasPrefix:@"n"])continue;
        // lsof escapes literal backslashes even in field output. Decode
        // them before resolving /var versus /private/var aliases.
        NSString *decoded=[[file substringFromIndex:1] stringByReplacingOccurrencesOfString:@"\\\\" withString:@"\\"];
        NSString *mappedPath=[decoded stringByResolvingSymlinksInPath];
        hasEngine|=[mappedPath hasPrefix:engine];
        hasPrefix|=[mappedPath hasPrefix:prefix];
        if(hasEngine && hasPrefix) { [membershipCache addObject:identity];return YES; }
    }
    // Wine can have its process name before it maps the executable from the prefix.
    // Remember confirmed membership only. The next poll must retry a miss.
    return NO;
}
// Only the first launch asks about Blizzard's setup program. It must never be counted
// as a client by the monitor, installer watch or close-client.
static NSArray *scanSession(BOOL *installerRunning) { @autoreleasepool {
    if(installerRunning)*installerRunning=NO;
    if(!membershipCache)membershipCache=[NSMutableSet set];
    if(membershipCache.count>256)[membershipCache removeAllObjects];
    NSString *engine=[runtime() stringByAppendingString:@"/"],*prefix=[join(root,@"environment") stringByAppendingString:@"/"];
    NSString *table=capture(@"/bin/ps",@[@"-axo",@"pid=,lstart=,comm="],@"C");
    if(!table)fail(@"session_check_failed");
    NSRegularExpression *rx=[NSRegularExpression regularExpressionWithPattern:@"^\\s*(\\d+)\\s+(\\S+\\s+\\S+\\s+\\d+\\s+\\S+\\s+\\d+)\\s+(.+)$" options:0 error:nil];
    NSMutableArray *found=[NSMutableArray array];
    for(NSString *line in [table componentsSeparatedByString:@"\n"]) {
        NSTextCheckingResult *m=[rx firstMatchInString:line options:0 range:NSMakeRange(0,line.length)];if(!m)continue;
        NSString *name=[line substringWithRange:[m rangeAtIndex:3]];
        // Blizzard's installer starts Battle.net as C:/Program Files (x86)/Battle.net/Battle.net.exe:
        // that name has forward slashes (REC-68, seen live), Battle.net's own processes backslashes.
        BOOL game=[name hasSuffix:@"Overwatch.exe"],client=[name hasSuffix:@"\\Battle.net.exe"] || [name hasSuffix:@"/Battle.net.exe"];
        BOOL installer=installerRunning && ([name hasSuffix:@"\\Battle.net-Setup.exe"] || [name hasSuffix:@"/Battle.net-Setup.exe"] ||
            [name hasSuffix:@"\\Battle.net-Setup-CN.exe"] || [name hasSuffix:@"/Battle.net-Setup-CN.exe"]);
        if(!game && !client && !installer)continue;
        NSString *pid=[line substringWithRange:[m rangeAtIndex:1]],*start=[line substringWithRange:[m rangeAtIndex:2]];
        if(!sessionMember(pid,start,engine,prefix))continue;
        if(installer)*installerRunning=YES;
        else [found addObject:@{@"pid":@(pid.intValue),@"identity":start,@"kind":game?@"game":@"client"}];
    }
    return found;
} }
static NSArray *sessionProcesses(void) { return scanSession(NULL); }
static BOOL focusSession(NSArray *processes) {
    for(NSString *kind in @[@"game",@"client"])for(NSDictionary *p in processes)if([p[@"kind"] isEqual:kind]) {
        NSRunningApplication *app=[NSRunningApplication runningApplicationWithProcessIdentifier:[p[@"pid"] intValue]];
        BOOL activated=app && [app activateWithOptions:NSApplicationActivateIgnoringOtherApps];
        event(@"session_existing",@{@"kind":kind,@"activated":@(activated)});return YES;
    }
    return NO;
}
static void prepareAfterSession(void);
// The record of each Overwatch run (portable_runs.h): the monitor says when one starts and ends.
static void runStarted(NSDictionary *process);
static void runPolled(void);
static void runEnded(void);
static BOOL runGone(void);
static NSString *monitorPath(void);
static pid_t setupProcess(NSString *file);
/* A monitor's look at the session: nil when it could not be made. ps or lsof can fail or run out of time
 * on a busy Mac, and a program caught as it starts or ends can't always be read. One such look used to
 * end the monitor, and with it the run's record and the preparation after the match; now it looks again
 * two seconds later. A look is also cut short when the monitor is told to end (cancelRequested). */
static NSArray *monitorLook(void) {
    @try {return sessionProcesses();}
    @catch(NSException *failed) {
        if(!cancelRequested)event(@"monitor_look_failed",@{@"code":[failed.name isEqual:@"SetupError"] ? failed.reason : @"unexpected_setup_error"});
        return nil;
    }
}
static void watchClient(void) {
    // The monitor has its own lock. It never holds setup.lock during a match. A launch
    // may still be stopping the last session's monitor (stopAfterSession).
    int fd=open(join(root,@"launch-monitor.lock").fileSystemRepresentation,O_CREAT|O_RDWR|O_NOFOLLOW,0600);
    if(fd<0)fail(@"monitor_lock_failed");
    flock(lockFD,LOCK_UN);close(lockFD);lockFD=-1;
    // One started by prepare-shaders waits out a monitor from before 1.4 (stopMonitor).
    BOOL locked=NO;for(int i=0;i<(monitorPrepareNow ? 1800 : 200) && !cancelRequested && !(locked=flock(fd,LOCK_EX|LOCK_NB)==0);i++)[NSThread sleepForTimeInterval:0.1];
    if(!locked){close(fd);return;}
    [[NSString stringWithFormat:@"%d",getpid()] writeToFile:monitorPath() atomically:YES encoding:NSUTF8StringEncoding error:nil];
    // The app names this preparation the shader cache update while the marker is there, or
    // Rebuild Shaders when it says "rebuild" (the request is still there until the helper runs).
    if(monitorPrepareNow && !cancelRequested) {
        BOOL rebuild=[fm fileExistsAtPath:join(root,@"cache/rebuild-shaders")];
        [(rebuild ? @"rebuild" : @"") writeToFile:join(root,@"cache/shader-update") atomically:YES encoding:NSUTF8StringEncoding error:nil];
        prepareAfterSession();
    }
    // It waits for a match as long as Battle.net stays open (until two minutes after it
    // closes), up to half a day, so a match started late is still prepared after.
    NSDate *deadline=[NSDate dateWithTimeIntervalSinceNow:12*3600],*seen=nil,*clientSeen=[NSDate date],*lastSeen=[NSDate date];BOOL played=NO,wasGame=NO;
    while(deadline.timeIntervalSinceNow>0 && !cancelRequested) {
        NSArray *rows=monitorLook();
        if(!rows) {[NSThread sleepForTimeInterval:cancelRequested ? 0 : 2];continue;}
        NSMutableArray *clients=[NSMutableArray array];BOOL game=NO;NSDictionary *gameProcess=nil;
        for(NSDictionary *p in rows) {if([p[@"kind"] isEqual:@"game"]) {game=YES;gameProcess=p;} else[clients addObject:p];}
        played|=game;
        if(game && !wasGame)runStarted(gameProcess);else if(game)runPolled();else if(wasGame)runEnded();
        // The session's record (portable_logs.h): when Overwatch ran, and when anything last did.
        if(rows.count)lastSeen=[NSDate date];
        if(game && !wasGame)recordGameStarted(monitorSession);else if(!game && wasGame)recordGameEnded(monitorSession);
        wasGame=game;
        if(clients.count)clientSeen=[NSDate date];
        if(!game)seen=nil;else if(!seen)seen=[NSDate date];
        if(!game && -clientSeen.timeIntervalSinceNow>120)break;
        if(seen && -seen.timeIntervalSinceNow>=25) {
            [membershipCache removeAllObjects];
            NSArray *fresh=monitorLook();BOOL stillGame=NO;
            if(!fresh) {[NSThread sleepForTimeInterval:cancelRequested ? 0 : 2];continue;}
            for(NSDictionary *p in fresh)stillGame|=[p[@"kind"] isEqual:@"game"];
            if(stillGame)for(NSDictionary *p in fresh)if([p[@"kind"] isEqual:@"client"] && [clients containsObject:p])kill([p[@"pid"] intValue],SIGTERM);
            event(@"client_monitor_finished",@{@"game_running":@(stillGame)});break;
        }
        [NSThread sleepForTimeInterval:2];
    }
    if(played && !cancelRequested)prepareAfterSession();
    // Told to end after the game closed and before the next look saw it: the run keeps its end.
    else if(wasGame && runGone()) {recordGameEnded(monitorSession);runEnded();}
    recordSessionEnded(monitorSession,lastSeen);
    if(setupProcess(monitorPath())==0)[fm removeItemAtPath:monitorPath() error:nil];
    close(fd);
}
/* The displays as Wine takes them in when its session starts: each online display, which
 * one is main, where it sits, its size in points and pixels, and what it mirrors. Wine
 * keeps that layout for the whole session, and Battle.net's update Agent can keep a
 * session alive long after the client closes. After the owner unplugged an external main
 * display (QA, 2026-10-01), Overwatch started in such a session found "No usable outputs"
 * and said "No compatible graphics hardware was found". nil if the displays can't be read. */
static NSString *displaySignature(void) {
    CGDirectDisplayID ids[16];uint32_t count=0;
    if(CGGetOnlineDisplayList(16,ids,&count)!=kCGErrorSuccess || !count)return nil;
    NSMutableArray *parts=[NSMutableArray array];
    for(uint32_t i=0;i<count;i++) {
        CGRect bounds=CGDisplayBounds(ids[i]);size_t pixelWidth=0,pixelHeight=0;
        CGDisplayModeRef mode=CGDisplayCopyDisplayMode(ids[i]);
        if(mode){pixelWidth=CGDisplayModeGetPixelWidth(mode);pixelHeight=CGDisplayModeGetPixelHeight(mode);CGDisplayModeRelease(mode);}
        [parts addObject:[NSString stringWithFormat:@"%u%@ %.0f,%.0f %.0fx%.0f %zux%zu m%u",ids[i],CGDisplayIsMain(ids[i])?@" main":@"",
            bounds.origin.x,bounds.origin.y,bounds.size.width,bounds.size.height,pixelWidth,pixelHeight,CGDisplayMirrorsDisplay(ids[i])]];
    }
    [parts sortUsingSelector:@selector(compare:)];
    return [parts componentsJoinedByString:@"; "];
}
