// Include the manager here so the test can hold its state lock without adding a production hook.
#import "pipeline_cache.c"

@interface DXMTPipelineCache (ArchiveContention)
- (BOOL)checkBusyLookup:(id<MTLBinaryArchive>)archive ready:(BOOL)ready;
@end

@implementation DXMTPipelineCache (ArchiveContention)
- (BOOL)checkBusyLookup:(id<MTLBinaryArchive>)archive ready:(BOOL)ready {
  // Model the end of the startup budget, with and without publication.
  _lock = (os_unfair_lock)OS_UNFAIR_LOCK_INIT;
  atomic_init(&_stateContentions, 0);
  atomic_init(&_misses, 0);
  atomic_init(&_hits, 0);
  atomic_init(&_startupDone, false);
  _loadedArchives = archive ? [@[archive] copy] : nil;
  if (ready) atomic_store_explicit(&_startupDone, true, memory_order_release);

  dispatch_semaphore_t done = dispatch_semaphore_create(0);
  __block BOOL passed = NO;
  os_unfair_lock_lock(&_lock);
  dispatch_async(dispatch_get_global_queue(QOS_CLASS_DEFAULT, 0), ^{
    @autoreleasepool {
      MTLRenderPipelineDescriptor *descriptor = [MTLRenderPipelineDescriptor new];
      unsigned reason = 0;
      NSString *key = [@"a" stringByPaddingToLength:64 withString:@"a" startingAtIndex:0];
      id<MTLRenderPipelineState> state = [self lookup:key descriptor:descriptor cost:NULL reason:&reason known:NULL];
      passed = !state && reason == 3 && descriptor.binaryArchives.firstObject == (ready ? archive : nil);
      [state release];
      [descriptor release];
      dispatch_semaphore_signal(done);
    }
  });
  long timeout = dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC));
  os_unfair_lock_unlock(&_lock);
  dispatch_release(done);
  return !timeout && passed;
}
@end

int main(void) {
  @autoreleasepool {
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    MTLBinaryArchiveDescriptor *descriptor = [MTLBinaryArchiveDescriptor new];
    id<MTLBinaryArchive> archive = [device newBinaryArchiveWithDescriptor:descriptor error:NULL];
    if (!archive) { fprintf(stderr, "A Metal device and archive are required.\n"); return 2; }
    if (![[DXMTPipelineCache new] checkBusyLookup:archive ready:NO]) {
      fprintf(stderr, "Busy lookup failed before startup completed.\n");
      return 3;
    }
    if (![[DXMTPipelineCache new] checkBusyLookup:nil ready:YES]) {
      fprintf(stderr, "Busy lookup failed with no loaded archives.\n");
      return 4;
    }
    if (![[DXMTPipelineCache new] checkBusyLookup:archive ready:YES]) {
      fprintf(stderr, "Busy lookup failed with a published archive.\n");
      return 5;
    }
    return 0;
  }
}
