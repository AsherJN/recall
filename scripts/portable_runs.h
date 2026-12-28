/* Runs (Recall 2.0 Preview; REC-154 the session summary, REC-155 the crash note). A run is one
 * Overwatch process, from when the session's monitor first sees it until it is gone. For each the
 * monitor keeps a small record, runs/<UTC start>.json in the data folder: apart from the logs, so
 * pruning logs never removes it, and on every session, whatever the logging setting. The newest
 * 300 are kept. Nothing in a record names an account, a user or a serial number, and nothing leaves
 * the Mac unless the player saves the logs and sends them.
 *
 * What a record holds:
 *   id, started, ended, minutes   when it was played;
 *   engine, runtime               which engine ran it (portable_engine.h) and that engine's build;
 *   display                       the main display: built in or not, its pixels and refresh rate;
 *   picture                       the game's own settings as it closed: resolution, window mode,
 *                                 preset, render scale, frame-rate cap; MetalFX and Game Mode;
 *   frames                        the graphics layer's numbers for the run (DXMT_SESSION_REPORT,
 *                                 session_numbers.c): frame rate, 1% low, long frames, latency;
 *   start_seconds                 from the process starting to its first picture;
 *   fex_cache_mb                  on the FEX engine, what its disk cache held as the game started
 *                                 (portable_engine.h). Battle.net's own part is about 60 MB and
 *                                 Overwatch's about 900 MB once it has run, so under 256 MB the game
 *                                 started with its code translated afresh: a slower start;
 *   async_shaders                 on the FEX engine, whether the game started with Smooth shader
 *                                 loading, which players have unless they turn it off (portable_renderer.h);
 *   trim_render_targets           the same for Efficient rendering;
 *   ending, details_captured      how it ended (below), and whether there is detail to send;
 *   conditions                    what makes a session unusual: on battery, Low Power Mode, a hot
 *                                 Mac, how short of memory macOS was (memory_pressure, its own
 *                                 level: 1 normal, 2 warn, 4 critical; swap_used_mb, the swap in
 *                                 use; the worst of each), and how many shaders were learned.
 *
 * How a run ended, from what the engine and the game leave beside the session's logs:
 *   quit              the game's exit record (WINE_EXIT_REPORT, the engine's ntdll) has status 0; or
 *                     the player closed the game from Recall (stop --quiet 1: Quit Both before an
 *                     engine switch), which leaves no record but is no surprise (stopped_by_recall);
 *   crashed           the exit record has an error status (an unhandled exception: its code, module
 *                     and offset are in the record); or Overwatch wrote its own error report during
 *                     the run; or the graphics layer ended the game after macOS revoked its GPU
 *                     access (graphics_lost, which Recall already has a notice for);
 *   froze             no exit record, and Recall's own stop ended the session (Force Quit: the
 *                     player had just said the game was stuck), or the picture had stopped for
 *                     fifteen seconds while the game was running in front, however it was closed;
 *   closed_by_itself  anything else: the game ended with a status of its own choosing, or without a
 *                     record at all. Recall can't tell a crash it never saw from the player ending
 *                     the game another way, so the app speaks up only when it happens twice in a row
 *                     (runs reports unexplained_closes_in_a_row).
 * details_captured is true when there is something to send: an exception in the exit record,
 * Overwatch's own error report, or a session started with the Crashes logging preset.
 *
 * When a run ended: its monitor notes it within ten seconds of the game going. A monitor that was
 * stopped first leaves the record as still running: one that is stopped just after the game went
 * (Force Quit, then Play at once: the launch stops the old session's monitor) finishes it on its
 * way out (runGone), and any other is finished by whoever next reads the runs (finishStaleRuns),
 * with the end the game's own exit record gives, or Recall's stop, or the last time the graphics
 * layer wrote its numbers. */
#import <IOKit/ps/IOPowerSources.h>
static NSString *runsFolder(void) { return join(root,@"runs"); }
static NSString *runPath(NSString *identifier) { return join(runsFolder(),[identifier stringByAppendingString:@".json"]); }
static BOOL validRunName(NSString *name) { return matches(name,@"^[0-9]{8}T[0-9]{6}Z(-[0-9]{1,2})?\\.json$"); }
static NSDictionary *readRecord(NSString *path) {
    if([[fm attributesOfItemAtPath:path error:nil][NSFileSize] unsignedLongLongValue]>(1ULL<<20))return nil;
    NSData *data=[NSData dataWithContentsOfFile:path];
    id value=data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
    return [value isKindOfClass:NSDictionary.class] ? value : nil;
}
// A record that can't be written is left: a summary never stops a session.
static void writeRecord(NSDictionary *record) {
    [fm createDirectoryAtPath:runsFolder() withIntermediateDirectories:YES attributes:@{NSFilePosixPermissions:@0700} error:nil];
    NSData *data=[NSJSONSerialization dataWithJSONObject:record options:NSJSONWritingSortedKeys error:nil];
    [data writeToFile:runPath(record[@"id"]) options:NSDataWritingAtomic error:nil];
}
static NSArray *runNames(void) {
    NSMutableArray *names=[NSMutableArray array];
    for(NSString *name in [fm contentsOfDirectoryAtPath:runsFolder() error:nil])if(validRunName(name))[names addObject:name];
    [names sortUsingSelector:@selector(compare:)];
    return names;
}
static const NSUInteger runsKept=300;
static void pruneRuns(void) {
    NSArray *names=runNames();
    for(NSUInteger i=0;i+runsKept<names.count;i++)[fm removeItemAtPath:join(runsFolder(),names[i]) error:nil];
}
// The main display, without anything that names it: built in or not, pixels, refresh rate.
static NSDictionary *runDisplay(void) {
    CGDirectDisplayID display=CGMainDisplayID();
    NSMutableDictionary *details=[@{@"built_in":@((BOOL)(CGDisplayIsBuiltin(display)!=0))} mutableCopy];
    CGDisplayModeRef mode=CGDisplayCopyDisplayMode(display);
    if(mode) {
        details[@"width"]=@(CGDisplayModeGetPixelWidth(mode));details[@"height"]=@(CGDisplayModeGetPixelHeight(mode));
        CGDisplayModeRelease(mode);
    }
    NSString *refresh=displayRefresh();
    if(refresh)details[@"refresh"]=@(refresh.integerValue);
    return details;
}
static BOOL onBattery(void) {
    CFTypeRef sources=IOPSCopyPowerSourcesInfo();
    if(!sources)return NO;
    CFStringRef type=IOPSGetProvidingPowerSourceType(sources);
    BOOL battery=type && CFEqual(type,CFSTR(kIOPMBatteryPowerKey));
    CFRelease(sources);
    return battery;
}
// How many pipelines Overwatch has taught Recall so far (the files the shader pack is made from).
static NSUInteger learnedShaders(void) {
    NSString *folder=join(root,@"cache/pipelines");NSUInteger count=0;
    for(NSString *name in [fm contentsOfDirectoryAtPath:folder error:nil])
        count+=[fm contentsOfDirectoryAtPath:join(join(folder,name),@"recipes") error:nil].count;
    return count;
}
// The game's picture settings as they are now (its Settings_v0.ini), plus what the launch chose.
static NSDictionary *runPicture(NSDictionary *session) {
    NSMutableDictionary *picture=[NSMutableDictionary dictionary];
    NSArray *lines=gameSettingsLines();
    if(lines) {
        NSMutableDictionary *mode=[NSMutableDictionary dictionary];
        for(NSString *key in @[@"WindowMode",@"WindowedFullscreen"]) { NSString *value=gameSetting(lines,@"[Render.13]",key);if(value)mode[key]=value; }
        picture[@"window_mode"]=displayModeName(mode);
        BOOL windowed=[picture[@"window_mode"] isEqual:@"windowed"];
        NSInteger width=0,height=0;
        if(pixelCount(gameSetting(lines,@"[Render.13]",windowed ? @"WindowedWidth" : @"FullScreenWidth"),&width) &&
           pixelCount(gameSetting(lines,@"[Render.13]",windowed ? @"WindowedHeight" : @"FullScreenHeight"),&height)) {
            picture[@"width"]=@(width);picture[@"height"]=@(height);
        }
        // Only whole numbers and plain decimals pass: the file is the game's, but a report is sent on.
        for(NSArray *pair in @[@[@"GFXPresetLevel",@"preset"],@[@"FrameRateCap",@"frame_rate_cap"],@[@"UseCustomWorldScale",@"custom_render_scale"],
                               @[@"MinWorldScale",@"render_scale_min"],@[@"MaxWorldScale",@"render_scale_max"],@[@"FullScreenRefresh",@"refresh"]]) {
            NSString *value=gameSetting(lines,@"[Render.13]",pair[0]);
            if(matches(value,@"^[0-9]{1,6}(\\.[0-9]{1,6})?$"))picture[pair[1]]=@(value.doubleValue);
        }
    }
    for(NSString *key in @[@"metalfx",@"game_mode"])if([session[key] isKindOfClass:NSNumber.class])picture[key]=session[key];
    return picture;
}
// The run this monitor is watching.
static NSMutableDictionary *run;
static pid_t runPID;
static NSDate *runBegan,*runPictureStopped;
static BOOL runFroze;
static NSUInteger runLearnedAtStart;
static NSString *runSessionFolder(void) { return validSessionName(run[@"session"]) ? join(sessionsFolder(),run[@"session"]) : nil; }
static NSDictionary *runFile(NSString *prefix) {
    NSString *folder=runSessionFolder();
    return folder ? readRecord(join(folder,[NSString stringWithFormat:@"%@-%d.json",prefix,runPID])) : nil;
}
static void runSample(void) {
    NSMutableDictionary *conditions=[run[@"conditions"] mutableCopy] ?: [NSMutableDictionary dictionary];
    if(onBattery())conditions[@"on_battery"]=@YES;
    if(NSProcessInfo.processInfo.lowPowerModeEnabled)conditions[@"low_power_mode"]=@YES;
    NSInteger heat=NSProcessInfo.processInfo.thermalState;
    if(heat>[conditions[@"thermal_state"] integerValue])conditions[@"thermal_state"]=@(heat);
    // How short of memory macOS was. A Mac three days up, at warn with 8.9 GB of swap in use, handed
    // every app its keys and mouse late, Overwatch's included (the owner's play-test, December 15, 2026).
    int pressure=0;size_t size=sizeof(pressure);
    if(!sysctlbyname("kern.memorystatus_vm_pressure_level",&pressure,&size,NULL,0) && pressure>[conditions[@"memory_pressure"] integerValue])
        conditions[@"memory_pressure"]=@(pressure);
    struct xsw_usage swap;size=sizeof(swap);
    if(!sysctlbyname("vm.swapusage",&swap,&size,NULL,0)) {
        long long used=(long long)(swap.xsu_used>>20);
        if(!conditions[@"swap_used_mb"] || used>[conditions[@"swap_used_mb"] longLongValue])conditions[@"swap_used_mb"]=@(used);
    }
    run[@"conditions"]=conditions;
}
/* The monitor saw Overwatch start: PROCESS is its row from sessionProcesses (pid, and when macOS
 * says the process started). The record is written at once, as still running, so a monitor that is
 * stopped mid-game leaves it for the next one to finish (finishStaleRuns). */
static void runStarted(NSDictionary *process) {
    if(run)return;
    @try {
        NSDate *now=[NSDate date];
        NSDateFormatter *format=[NSDateFormatter new];format.locale=[NSLocale localeWithLocaleIdentifier:@"en_US_POSIX"];
        format.timeZone=[NSTimeZone timeZoneForSecondsFromGMT:0];format.dateFormat=@"yyyyMMdd'T'HHmmss'Z'";
        NSString *stamp=[format stringFromDate:now],*identifier=stamp;
        for(int i=2;i<100 && [fm fileExistsAtPath:runPath(identifier)];i++)identifier=[NSString stringWithFormat:@"%@-%d",stamp,i];
        NSString *engine=runtime();
        run=[@{@"schema":@1,@"id":identifier,@"started":isoTime(now),@"ending":@"running",@"pid":process[@"pid"],
               @"engine":engineKind(engine),@"runtime":state()[@"active_runtime"] ?: @"",@"display":runDisplay()} mutableCopy];
        if(validSessionName(monitorSession))run[@"session"]=monitorSession;
        // ps prints the start in the Mac's own time zone: "Sat Dec 13 12:10:01 2026".
        NSDateFormatter *started=[NSDateFormatter new];started.locale=format.locale;started.dateFormat=@"EEE MMM d HH:mm:ss yyyy";
        NSDate *processStarted=[process[@"identity"] isKindOfClass:NSString.class] ? [started dateFromString:process[@"identity"]] : nil;
        if(processStarted)run[@"process_started_unix_ms"]=@((long long)(processStarted.timeIntervalSince1970*1000));
        if(fexEngine(engine)) {run[@"fex_cache_mb"]=@(fexCacheMB());run[@"async_shaders"]=@(launchedWith(asyncLine));run[@"trim_render_targets"]=@(launchedWith(trimLine));}
        runPID=[process[@"pid"] intValue];runBegan=now;runPictureStopped=nil;runFroze=NO;runLearnedAtStart=learnedShaders();
        runSample();
        writeRecord(run);pruneRuns();
    } @catch(NSException *ignored) { (void)ignored;run=nil; }
}
/* While the game runs, every couple of seconds: the conditions, and whether the picture has stopped.
 * The graphics layer rewrites its numbers every ten seconds for as long as the process is alive,
 * with the time of the last frame: a file that keeps being rewritten while that time stands still
 * is a game that runs and shows nothing new. In front, for fifteen seconds, that is a freeze. */
static void runPolled(void) {
    if(!run)return;
    @try {
        runSample();
        NSDictionary *frames=runFile(@"frames");
        long long updated=[frames[@"updated_unix_ms"] longLongValue],last=[frames[@"last_frame_unix_ms"] longLongValue];
        long long now=(long long)(NSDate.date.timeIntervalSince1970*1000);
        BOOL stopped=frames && now-updated<25000 && updated-last>=15000 &&
                     NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier==runPID;
        if(!stopped)runPictureStopped=nil;
        else if(!runPictureStopped) {runPictureStopped=[NSDate date];runFroze=YES;}
    } @catch(NSException *ignored) { (void)ignored; }
}
// Overwatch's own error reports written since START (Documents/Overwatch/Logs/errors).
static BOOL gameErrorReport(NSDate *start) {
    NSString *profile=windowsProfile();
    NSString *folder=profile ? join(profile,@"Documents/Overwatch/Logs/errors") : nil;
    for(NSString *name in [fm contentsOfDirectoryAtPath:folder error:nil]) {
        NSDate *changed=[fm attributesOfItemAtPath:join(folder,name) error:nil][NSFileModificationDate];
        if(changed && [changed compare:start]!=NSOrderedAscending)return YES;
    }
    return NO;
}
// stop leaves the time here, and "quiet" after it when the player only closed the game (Quit Both);
// without, the player said it was stuck (Force Quit). A run it ended reads it.
static NSString *stoppedPath(void) { return join(runsFolder(),@"stopped-by-recall"); }
static void noteStopped(BOOL quiet) {
    [fm createDirectoryAtPath:runsFolder() withIntermediateDirectories:YES attributes:@{NSFilePosixPermissions:@0700} error:nil];
    [[isoTime([NSDate date]) stringByAppendingString:quiet ? @" quiet" : @""] writeToFile:stoppedPath() atomically:YES encoding:NSUTF8StringEncoding error:nil];
}
/* Finishes RECORD (a run still marked running) from what its session's folder holds for PID. ENDED is
 * when its monitor saw the game gone; no monitor saw a STALE run end, and ENDED is then only what
 * is left when nothing says better. */
static NSDictionary *finishedRun(NSDictionary *started, pid_t pid, NSDate *began, NSDate *ended, BOOL stale, BOOL froze, NSInteger learned) {
    NSMutableDictionary *record=[started mutableCopy];
    NSString *folder=validSessionName(record[@"session"]) ? join(sessionsFolder(),record[@"session"]) : nil;
    NSDictionary *(^file)(NSString *)=^NSDictionary *(NSString *prefix) {
        return folder ? readRecord(join(folder,[NSString stringWithFormat:@"%@-%d.json",prefix,pid])) : nil;
    };
    NSDictionary *session=folder ? readRecord(join(folder,@"session.json")) : nil;
    NSDictionary *frames=file(@"frames"),*exit=file(@"exit"),*gpu=file(@"gpu-Overwatch.exe");
    NSArray<NSString *> *stopped=[[NSString stringWithContentsOfFile:stoppedPath() encoding:NSUTF8StringEncoding error:nil] componentsSeparatedByString:@" "];
    BOOL byRecall=stopped.firstObject.length && [stopped.firstObject compare:record[@"started"]]!=NSOrderedAscending;
    BOOL quiet=byRecall && stopped.count>1 && [stopped[1] isEqual:@"quiet"];
    long long exitMs=[exit[@"time_unix_ms"] longLongValue],framesMs=[frames[@"updated_unix_ms"] longLongValue];
    if(stale) {
        // The game's own record of its end says when. Without one, Recall's stop does, if the game
        // was still writing its numbers in the minute before it (the stop ended this run and not a
        // later one); or the last time it wrote them, which is at most ten seconds early.
        NSDate *stop=byRecall ? [[NSISO8601DateFormatter new] dateFromString:stopped.firstObject] : nil;
        long long stopMs=stop ? (long long)(stop.timeIntervalSince1970*1000) : 0;
        if(exitMs>0)ended=[NSDate dateWithTimeIntervalSince1970:exitMs/1000.0];
        else if(stop && (framesMs<=0 || (stopMs>=framesMs-1000 && stopMs-framesMs<=60000)))ended=stop;
        else if(framesMs>0)ended=[NSDate dateWithTimeIntervalSince1970:framesMs/1000.0];
    } else {
        // The engine's own times are closer than the monitor's two-second (later ten-second) look.
        long long endedMs=MAX(exitMs,framesMs);
        if(endedMs>0 && endedMs<=(long long)(ended.timeIntervalSince1970*1000))ended=[NSDate dateWithTimeIntervalSince1970:endedMs/1000.0];
    }
    record[@"ended"]=isoTime(ended);
    record[@"minutes"]=@(round(MAX(0,[ended timeIntervalSinceDate:began])/6.0)/10.0);
    if(frames) {
        NSMutableDictionary *numbers=[NSMutableDictionary dictionary];
        for(NSString *key in @[@"frames",@"active_seconds",@"pauses",@"pause_seconds",@"width",@"height",@"fps_average",@"fps_1_percent_low",
                               @"interval_ms",@"over_25ms",@"over_50ms",@"over_100ms",@"latency_ms",@"dropped"])
            if([frames[key] isKindOfClass:NSNumber.class] || [frames[key] isKindOfClass:NSDictionary.class])numbers[key]=frames[key];
        record[@"frames"]=numbers;
        long long first=[frames[@"first_frame_unix_ms"] longLongValue],process=[record[@"process_started_unix_ms"] longLongValue];
        if(first>0 && process>0 && first>=process && first-process<3600000)record[@"start_seconds"]=@(round((first-process)/100.0)/10.0);
    }
    record[@"picture"]=runPicture(session);
    NSMutableDictionary *conditions=[record[@"conditions"] mutableCopy] ?: [NSMutableDictionary dictionary];
    if(learned>=0)conditions[@"shaders_learned"]=@(learned);
    record[@"conditions"]=conditions;
    BOOL report=gameErrorReport(began),lost=[gpu[@"ended_process"] isEqual:@YES];
    unsigned long long status=[exit[@"status"] unsignedLongLongValue];
    NSString *ending;
    if(lost) {ending=@"crashed";record[@"graphics_lost"]=@YES;}
    else if(exit && status==0)ending=@"quit";
    else if(exit && status>=0x80000000ULL)ending=@"crashed";
    else if(report)ending=@"crashed";
    else if(!exit && (froze || (byRecall && !quiet)))ending=@"froze";
    else if(!exit && quiet)ending=@"quit";
    else ending=@"closed_by_itself";
    record[@"ending"]=ending;
    if(exit) {
        record[@"exit_status"]=exit[@"status"];
        NSDictionary *exception=exit[@"last_exception"];
        if([exception isKindOfClass:NSDictionary.class]) {
            NSMutableDictionary *kept=[NSMutableDictionary dictionary];
            for(NSString *key in @[@"code",@"module",@"offset",@"access"])
                if([exception[key] isKindOfClass:NSNumber.class] || matches(exception[key],@"^[A-Za-z0-9._ -]{0,63}$"))kept[key]=exception[key];
            record[@"exception"]=kept;
        }
    }
    if(byRecall && !exit)record[@"stopped_by_recall"]=@YES;
    BOOL logged=[session[@"logging"] isKindOfClass:NSString.class] && [[session[@"logging"] componentsSeparatedByString:@","] containsObject:@"crashes"];
    record[@"details_captured"]=@((BOOL)(record[@"exception"]!=nil || report || logged));
    [record removeObjectForKey:@"pid"];
    return record;
}
// The monitor saw that Overwatch is gone.
static void runEnded(void) {
    if(!run)return;
    @try { writeRecord(finishedRun(run,runPID,runBegan,[NSDate date],NO,runFroze,(NSInteger)learnedShaders()-(NSInteger)runLearnedAtStart)); }
    @catch(NSException *ignored) { (void)ignored; }
    run=nil;
}
// The run this monitor watches has no process any more (asked of macOS, without a look at the session).
static BOOL runGone(void) { return run && runPID>0 && kill(runPID,0)!=0 && errno==ESRCH; }
/* A record still marked running whose process is gone: its monitor was stopped first. It is
 * finished from the files of its session, with the end they give (finishedRun); the record itself
 * was last written when the run started. */
static void finishStaleRuns(void) {
    for(NSString *name in runNames()) {
        NSDictionary *record=readRecord(join(runsFolder(),name));
        if(![record[@"ending"] isEqual:@"running"])continue;
        pid_t pid=[record[@"pid"] intValue];
        if(pid>0 && pid!=runPID && kill(pid,0)==0)continue;  // still playing, under another monitor
        if(run && [run[@"id"] isEqual:record[@"id"]])continue;
        NSDate *began=[[NSISO8601DateFormatter new] dateFromString:record[@"started"]] ?: [NSDate date];
        NSDate *changed=[fm attributesOfItemAtPath:join(runsFolder(),name) error:nil][NSFileModificationDate] ?: began;
        @try { writeRecord(finishedRun(record,pid,began,changed,YES,NO,-1)); } @catch(NSException *ignored) { (void)ignored; }
    }
}
// Finished runs, newest first.
static NSArray *finishedRuns(NSUInteger limit) {
    finishStaleRuns();
    NSMutableArray *found=[NSMutableArray array];
    for(NSString *name in runNames().reverseObjectEnumerator) {
        if(found.count>=limit)break;
        NSDictionary *record=readRecord(join(runsFolder(),name));
        if(record && ![record[@"ending"] isEqual:@"running"])[found addObject:record];
    }
    return found;
}
/* runs [--limit N]: the newest finished runs (20 unless told), newest first, for the app's crash
 * note, with how many of the latest closed by themselves in a row. */
static NSDictionary *runList(NSUInteger limit) {
    NSArray *found=finishedRuns(limit);NSUInteger unexplained=0;
    for(NSDictionary *record in finishedRuns(runsKept)) { if(![record[@"ending"] isEqual:@"closed_by_itself"])break;unexplained++; }
    return @{@"runs":found,@"unexplained_closes_in_a_row":@(unexplained)};
}
static NSString *wholeNumber(id value) { return [value isKindOfClass:NSNumber.class] ? [NSString stringWithFormat:@"%ld",lround([value doubleValue])] : @"?"; }
/* performance --output <file> [--app <text>]: every kept run as text, newest first, always in
 * English and always the same shape, for Save Logs (Performance.txt). APP is the app's own name
 * for its build ("Recall 2.0 Preview (1.9.0)"); letters, digits, spaces, dots and brackets only. */
static NSString *performanceText(NSString *app) {
    NSMutableString *text=[NSMutableString stringWithString:@"Recall performance by session, newest first\n"];
    unsigned long long memory=NSProcessInfo.processInfo.physicalMemory;
    NSOperatingSystemVersion os=NSProcessInfo.processInfo.operatingSystemVersion;
    [text appendFormat:@"%@ · %@ · %llu GB · macOS %ld.%ld.%ld\n",matches(app,@"^[A-Za-z0-9 ._()-]{1,80}$") ? app : @"Recall",chipName() ?: @"Apple silicon",
        (memory+(1ULL<<29))>>30,(long)os.majorVersion,(long)os.minorVersion,(long)os.patchVersion];
    [text appendString:@"Frame rate counts the frames the game handed to the display; a long frame took over 25 ms; latency is from a frame being handed over to it being on screen.\n"];
    NSDateFormatter *day=[NSDateFormatter new];day.locale=[NSLocale localeWithLocaleIdentifier:@"en_US_POSIX"];day.dateFormat=@"yyyy-MM-dd HH:mm";
    NSDateFormatter *clock=[NSDateFormatter new];clock.locale=day.locale;clock.dateFormat=@"HH:mm";
    NSISO8601DateFormatter *iso=[NSISO8601DateFormatter new];
    NSArray *found=finishedRuns(runsKept);
    if(!found.count)[text appendString:@"\nNo sessions yet.\n"];
    for(NSDictionary *record in found) {
        NSDate *started=[iso dateFromString:record[@"started"] ?: @""],*ended=[iso dateFromString:record[@"ended"] ?: @""];
        [text appendFormat:@"\n%@ to %@ (%@ min) · %@ engine (%@)\n",started ? [day stringFromDate:started] : @"?",ended ? [clock stringFromDate:ended] : @"?",
            wholeNumber(record[@"minutes"]),[record[@"engine"] isEqual:@"fex"] ? @"FEX" : @"Rosetta",record[@"runtime"] ?: @"?"];
        NSDictionary *display=record[@"display"],*picture=record[@"picture"],*frames=record[@"frames"],*conditions=record[@"conditions"];
        [text appendFormat:@"  Display: %@, %@x%@ at %@ Hz\n",[display[@"built_in"] isEqual:@YES] ? @"built in" : @"external",
            wholeNumber(display[@"width"]),wholeNumber(display[@"height"]),wholeNumber(display[@"refresh"])];
        NSString *scale=[picture[@"custom_render_scale"] isEqual:@1] && picture[@"render_scale_min"]
            ? ([picture[@"render_scale_min"] isEqual:picture[@"render_scale_max"] ?: picture[@"render_scale_min"]]
                ? [NSString stringWithFormat:@"%@%%",wholeNumber(picture[@"render_scale_min"])]
                : [NSString stringWithFormat:@"%@ to %@%%",wholeNumber(picture[@"render_scale_min"]),wholeNumber(picture[@"render_scale_max"])])
            : @"automatic";
        [text appendFormat:@"  Picture: %@x%@ %@, preset %@, render scale %@, frame cap %@, MetalFX %@, Game Mode %@\n",
            wholeNumber(picture[@"width"]),wholeNumber(picture[@"height"]),picture[@"window_mode"] ?: @"?",wholeNumber(picture[@"preset"]),scale,
            wholeNumber(picture[@"frame_rate_cap"]),[picture[@"metalfx"] isEqual:@YES] ? @"on" : @"off",[picture[@"game_mode"] isEqual:@NO] ? @"off" : @"on"];
        if([frames isKindOfClass:NSDictionary.class] && [frames[@"active_seconds"] doubleValue]>0) {
            double minutes=[frames[@"active_seconds"] doubleValue]/60.0;
            NSDictionary *interval=frames[@"interval_ms"],*latency=frames[@"latency_ms"];
            [text appendFormat:@"  Frame rate: %@ average, %@ 1%% low, %.1f long frames a minute, longest %@ ms\n",wholeNumber(frames[@"fps_average"]),
                wholeNumber(frames[@"fps_1_percent_low"]),[frames[@"over_25ms"] doubleValue]/MAX(minutes,1.0/60.0),wholeNumber(interval[@"max"])];
            if([latency[@"count"] longLongValue]>0)
                [text appendFormat:@"  Latency: %@ ms typical, %@ ms at the slowest 1%%\n",wholeNumber(latency[@"p50"]),wholeNumber(latency[@"p99"])];
            else [text appendString:@"  Latency: not measured\n"];
        } else [text appendString:@"  Frame rate: not measured\n  Latency: not measured\n"];
        [text appendFormat:@"  Start: %@\n",record[@"start_seconds"] ? [NSString stringWithFormat:@"%@ s to the first picture",wholeNumber(record[@"start_seconds"])] : @"not measured"];
        NSDictionary *endings=@{@"quit":@"quit",@"crashed":@"crashed",@"froze":@"froze",@"closed_by_itself":@"closed by itself"};
        NSMutableString *ending=[NSMutableString stringWithString:endings[record[@"ending"] ?: @""] ?: @"unknown"];
        if([record[@"graphics_lost"] isEqual:@YES])[ending appendString:@" (macOS took the graphics away)"];
        NSDictionary *exception=record[@"exception"];
        if([exception isKindOfClass:NSDictionary.class])
            [ending appendFormat:@" (exception 0x%08llx in %@ at %@)",[exception[@"code"] unsignedLongLongValue],[exception[@"module"] length] ? exception[@"module"] : @"unknown code",exception[@"offset"] ?: @"?"];
        else if([record[@"ending"] isEqual:@"closed_by_itself"] && record[@"exit_status"])[ending appendFormat:@" (exit status %@)",record[@"exit_status"]];
        else if([record[@"ending"] isEqual:@"quit"] && [record[@"stopped_by_recall"] isEqual:@YES])[ending appendString:@" (closed from Recall)"];
        [text appendFormat:@"  Ended: %@\n",ending];
        NSMutableArray *notes=[NSMutableArray array];
        if([conditions[@"on_battery"] isEqual:@YES])[notes addObject:@"on battery"];
        if([conditions[@"low_power_mode"] isEqual:@YES])[notes addObject:@"Low Power Mode"];
        if([conditions[@"thermal_state"] integerValue]>=2)[notes addObject:@"the Mac was hot"];
        else if([conditions[@"thermal_state"] integerValue]==1)[notes addObject:@"the Mac was warm"];
        NSInteger pressure=[conditions[@"memory_pressure"] integerValue];
        long long swapMB=[conditions[@"swap_used_mb"] longLongValue];
        if(pressure>=2)[notes addObject:[NSString stringWithFormat:@"%@%@",pressure>=4 ? @"the Mac was very low on memory" : @"the Mac was low on memory",
            swapMB>=1024 ? [NSString stringWithFormat:@" (%.1f GB of swap in use)",swapMB/1024.0] : @""]];
        if([record[@"engine"] isEqual:@"fex"] && [record[@"fex_cache_mb"] isKindOfClass:NSNumber.class] && [record[@"fex_cache_mb"] longLongValue]<256)
            [notes addObject:@"FEX was rebuilding its cache, so the start was slower"];
        if([record[@"async_shaders"] isEqual:@NO])[notes addObject:@"Smooth shader loading was off"];
        if([record[@"trim_render_targets"] isEqual:@NO])[notes addObject:@"Efficient rendering was off"];
        if([conditions[@"shaders_learned"] integerValue]>0)[notes addObject:[NSString stringWithFormat:@"%@ shaders learned",wholeNumber(conditions[@"shaders_learned"])]];
        [text appendFormat:@"  Notes: %@\n",notes.count ? [notes componentsJoinedByString:@"; "] : @"none"];
    }
    return text;
}
