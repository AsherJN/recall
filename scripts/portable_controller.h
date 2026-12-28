/* Controller check (Settings › Controls; controller-check --probe <controller_check.exe>; PR #89,
 * @Seglats): what Overwatch would get from the player's controller. The probe
 * (scripts/controller_check.c, in the app's Resources) runs with the active engine's Wine in a
 * prefix of its own, <root>/controller-check/prefix, never the game's: a copy of the game's
 * Windows folder and registry made for each check and removed after it (cloneGamePrefix). On APFS
 * the copy shares the files' storage, so it takes about a second and no room, and the check runs
 * on the Wine setup the game has. Where there is no game prefix to copy yet, Wine makes a new one,
 * which takes about half a minute and 400 MB while the check is open (controller_check_preparing).
 * Then each line the probe prints becomes one event:
 *   controller_check_started                                  Wine is starting the probe
 *   controller_waiting                                        no controller yet
 *   controller_connected {slot}                               one that Overwatch reads through XInput: an Xbox
 *                                                             controller, or one that Wine presents as one
 *   controller_connected {model, connection}                  one it reads itself: ps4 or ps5, on usb or
 *                                                             bluetooth (REC-185). The events below are
 *                                                             about the controller connected last
 *   controller_input {buttons, left_trigger, right_trigger}   XInput's wButtons and the triggers (0-255); a
 *                                                             PlayStation controller's in the same places
 *   controller_rate {updates}                                 updates in the last second
 *   controller_lost                                           the controller went away
 *   controller_check_ended                                    the check was closed
 * Refused while Battle.net or Overwatch runs (close_game_before_controller_check): a wired pad that
 * speaks the Xbox 360 protocol belongs to one Wine session at a time (bus_xbox360.c opens its USB
 * interface), so the check would see nothing of a pad the game holds. For the same reason a launch
 * ends a check that is still running (endControllerCheck).
 * The check runs until its standard input closes (the app closes it, or the app is gone) or it is
 * terminated; then Wine's processes for the check's prefix are ended. setup.lock is given up once
 * the probe runs, so the rest of the app carries on meanwhile. */
#include <copyfile.h>
#include <poll.h>
static NSString *controllerCheckPrefix(void) { return join(root,@"controller-check/prefix"); }
static NSDictionary *controllerCheckEnv(NSString *engine) {
    return @{@"PATH":@"/usr/bin:/bin:/usr/sbin:/sbin",@"HOME":join(root,@"home"),@"USER":@"player",@"TMPDIR":join(root,@"tmp"),
        @"WINEPREFIX":controllerCheckPrefix(),@"WINEARCH":@"win64",@"WINESERVER":join(engine,@"bin/wineserver"),
        @"WINELOADER":join(engine,@"bin/wine"),@"WINEDEBUG":@"-all",@"WINEDLLOVERRIDES":@"mscoree,mshtml="};
}
// Runs to the end or the deadline whatever was cancelled: the steps that tidy up after a check.
static void finishQuietly(NSTask *p, double seconds) {
    NSDate *deadline=[NSDate dateWithTimeIntervalSinceNow:seconds];
    while(p.running && deadline.timeIntervalSinceNow>0)[NSThread sleepForTimeInterval:0.05];
    if(p.running) {kill(p.processIdentifier,SIGKILL);[p waitUntilExit];}
}
// The check's prefix as a copy of the game's: its Windows folder, its registry and the stamp that
// says Wine set it up, with drives C: and Z: as Wine names them. NO when there is no game prefix
// or the copy fails; the caller then has Wine make one.
static BOOL cloneGamePrefix(void) {
    NSString *game=join(root,@"environment"),*check=controllerCheckPrefix();
    if(![fm fileExistsAtPath:join(game,@"system.reg")] || ![fm fileExistsAtPath:join(game,@"drive_c/windows/system32")])return NO;
    mkdirs(join(check,@"drive_c"));mkdirs(join(check,@"dosdevices"));
    if(copyfile(join(game,@"drive_c/windows").fileSystemRepresentation,join(check,@"drive_c/windows").fileSystemRepresentation,NULL,
                COPYFILE_ALL|COPYFILE_CLONE|COPYFILE_RECURSIVE|COPYFILE_NOFOLLOW))return NO;
    for(NSString *name in @[@"system.reg",@"user.reg",@"userdef.reg",@".update-timestamp"]) {
        if(![fm fileExistsAtPath:join(game,name)])continue;
        if(copyfile(join(game,name).fileSystemRepresentation,join(check,name).fileSystemRepresentation,NULL,COPYFILE_ALL|COPYFILE_CLONE|COPYFILE_NOFOLLOW))return NO;
    }
    return symlink("../drive_c",join(check,@"dosdevices/c:").fileSystemRepresentation)==0 &&
           symlink("/",join(check,@"dosdevices/z:").fileSystemRepresentation)==0;
}
// Removes the check's folder, and the folder Wine's server kept its socket in for that prefix
// (/tmp/.wine-<uid>/server-<device>-<file number>): a new prefix each check would leave one each time.
static void removeControllerCheck(void) {
    struct stat st;
    if(stat(controllerCheckPrefix().fileSystemRepresentation,&st)==0) {
        NSString *server=[NSString stringWithFormat:@"/tmp/.wine-%u/server-%llx-%llx",getuid(),(unsigned long long)st.st_dev,(unsigned long long)st.st_ino];
        // A server that ended leaves only its lock file; one still there keeps its socket, and its folder.
        if(![fm fileExistsAtPath:join(server,@"socket")]) {unlink(join(server,@"lock").fileSystemRepresentation);rmdir(server.fileSystemRepresentation);}
    }
    [fm removeItemAtPath:join(root,@"controller-check") error:nil];
}
// Ends Wine's processes for the check's prefix, if the prefix is there. Never fatal.
static void endControllerCheck(void) {
    if(![fm fileExistsAtPath:controllerCheckPrefix()])return;
    @try {
        NSString *engine=runtime();
        finishQuietly(task(join(engine,@"bin/wineserver"),@[@"-k"],controllerCheckEnv(engine),@"controller-check-stop.log"),10);
    } @catch(NSException *ignored) { (void)ignored; }
}
static void controllerCheckLine(NSString *line) {
    NSArray<NSString*> *p=[[line stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet] componentsSeparatedByString:@" "];
    NSString *head=p[0];
    if([head isEqual:@"waiting"] && p.count==1)event(@"controller_waiting",nil);
    else if([head isEqual:@"lost"] && p.count==1)event(@"controller_lost",nil);
    else if([head isEqual:@"slot"] && p.count==2 && matches(p[1],@"^[0-3]$"))event(@"controller_connected",@{@"slot":@(p[1].intValue)});
    else if([head isEqual:@"pad"] && p.count==3 && matches(p[1],@"^ps[45]$") && matches(p[2],@"^(usb|bluetooth)$"))
        event(@"controller_connected",@{@"model":p[1],@"connection":p[2]});
    else if([head isEqual:@"rate"] && p.count==2 && matches(p[1],@"^[0-9]{1,6}$"))event(@"controller_rate",@{@"updates":@(p[1].intValue)});
    // state B LT RT [LX LY RX RY]: the sticks are there from REC-140's probe (-32768 to 32767).
    else if([head isEqual:@"state"] && (p.count==4 || p.count==8) && matches(p[1],@"^[0-9a-f]{4}$") && matches(p[2],@"^[0-9]{1,3}$") && matches(p[3],@"^[0-9]{1,3}$")) {
        unsigned buttons=0;[[NSScanner scannerWithString:p[1]] scanHexInt:&buttons];
        NSMutableDictionary *fields=[@{@"buttons":@(buttons),@"left_trigger":@(p[2].intValue),@"right_trigger":@(p[3].intValue)} mutableCopy];
        if(p.count==8) {
            NSArray<NSString*> *names=@[@"left_x",@"left_y",@"right_x",@"right_y"];
            for(NSUInteger i=0;i<4;i++) {
                if(!matches(p[4+i],@"^-?[0-9]{1,5}$"))return;
                fields[names[i]]=@(MAX(-32768,MIN(32767,p[4+i].intValue)));
            }
        }
        event(@"controller_input",fields);
    }
}
static void controllerCheck(NSString *probe) {
    NSString *engine=runtime();
    BOOL isDirectory=NO;
    if(![probe isKindOfClass:NSString.class] || !probe.isAbsolutePath || ![probe.lastPathComponent isEqual:@"controller_check.exe"] ||
       ![fm fileExistsAtPath:probe isDirectory:&isDirectory] || isDirectory)fail(@"invalid_arguments");
    if(sessionProcesses().count)fail(@"close_game_before_controller_check");
    endControllerCheck();removeControllerCheck();   // one an app that was force-quit left behind
    NSDictionary *env=controllerCheckEnv(engine);
    NSString *wine=join(engine,@"bin/wine"),*server=join(engine,@"bin/wineserver");
    NSTask *p=nil;
    BOOL stopped=NO;
    @try {
        if(!cloneGamePrefix()) {
            removeControllerCheck();
            mkdirs(controllerCheckPrefix());
            event(@"controller_check_preparing",nil);
            if(waitTask(task(wine,@[@"wineboot.exe",@"-u"],env,@"controller-check-prepare.log"),180))fail(@"controller_check_prepare_failed");
            if(waitTask(task(server,@[@"-w"],env,@"controller-check-wait.log"),60))fail(@"controller_check_prepare_failed");
        }
        NSPipe *pipe=[NSPipe pipe];
        p=[NSTask new];p.executableURL=[NSURL fileURLWithPath:wine];p.arguments=@[probe];p.environment=env;
        p.currentDirectoryURL=[NSURL fileURLWithPath:root];
        p.standardInput=NSFileHandle.fileHandleWithNullDevice;p.standardOutput=pipe;p.standardError=NSFileHandle.fileHandleWithNullDevice;
        if(![p launchAndReturnError:nil])fail(@"process_launch_failed");
        childPID=p.processIdentifier;
        close(lockFD);lockFD=-1;
        event(@"controller_check_started",nil);
        int out=pipe.fileHandleForReading.fileDescriptor;
        NSMutableData *pending=[NSMutableData data];
        while(!cancelRequested && !stopped) {
            struct pollfd fds[2]={{out,POLLIN,0},{STDIN_FILENO,POLLIN,0}};
            int ready=poll(fds,2,250);
            if(ready<0 && errno!=EINTR)break;
            if(ready>0 && fds[1].revents) {
                // Whoever started the check closed it, or is gone.
                char ignored[256];ssize_t got=read(STDIN_FILENO,ignored,sizeof(ignored));
                if(got==0 || (got<0 && errno!=EINTR && errno!=EAGAIN))stopped=YES;
            }
            if(ready>0 && fds[0].revents) {
                char buffer[4096];ssize_t got=read(out,buffer,sizeof(buffer));
                if(got>0) {
                    [pending appendBytes:buffer length:(NSUInteger)got];
                    if(pending.length>65536)break;   // not the probe's lines
                    for(;;) {
                        const char *bytes=pending.bytes;const char *end=memchr(bytes,'\n',pending.length);
                        if(!end)break;
                        NSString *line=[[NSString alloc] initWithBytes:bytes length:(NSUInteger)(end-bytes) encoding:NSUTF8StringEncoding];
                        [pending replaceBytesInRange:NSMakeRange(0,(NSUInteger)(end-bytes)+1) withBytes:NULL length:0];
                        if(line.length)controllerCheckLine(line);
                    }
                } else if(got==0 || (errno!=EINTR && errno!=EAGAIN))break;
            }
            // Wine's services can keep the pipe open after the probe itself is gone.
            if(!p.running && !(ready>0 && fds[0].revents))break;
        }
    } @finally {
        BOOL cancelled=cancelRequested!=0;
        if(p.running)kill(p.processIdentifier,SIGTERM);
        childPID=0;
        @try { finishQuietly(task(server,@[@"-k"],env,@"controller-check-stop.log"),10); } @catch(NSException *ignored) { (void)ignored; }
        if(p)finishQuietly(p,3);
        removeControllerCheck();
        stopped|=cancelled;
        cancelRequested=0;
    }
    // Closed by the app (or terminated) is the normal end; anything else is the probe or Wine giving up.
    if(!stopped)fail(@"controller_check_stopped");
    event(@"controller_check_ended",nil);
}
