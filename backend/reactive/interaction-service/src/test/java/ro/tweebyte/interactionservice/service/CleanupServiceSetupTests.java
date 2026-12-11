/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.service;

import java.io.IOException;
import java.util.Properties;
import java.util.concurrent.RejectedExecutionException;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.core.io.FileSystemResource;
import org.springframework.core.io.support.PropertiesLoaderUtils;
import org.springframework.test.util.ReflectionTestUtils;
import reactor.core.publisher.Flux;
import reactor.core.scheduler.Scheduler;

import ro.tweebyte.interactionservice.repository.FollowRepository;
import ro.tweebyte.interactionservice.repository.LikeRepository;
import ro.tweebyte.interactionservice.repository.ReplyRepository;
import ro.tweebyte.interactionservice.repository.RetweetRepository;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.timeout;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * Tests that CleanupService.startCleanupTasks() and shutdownScheduler() correctly wire
 * the Scheduler. The cleanup WORK methods (cleanupOrphanLikes, etc.) are covered by
 * CleanupServiceTests and CleanupServiceBranchTests; this suite only exercises the
 * scheduler lifecycle.
 */
@ExtendWith(MockitoExtension.class)
class CleanupServiceSetupTests {

	@Mock
	private TweetService tweetService;

	@Mock
	private FollowRepository followRepository;

	@Mock
	private LikeRepository likeRepository;

	@Mock
	private ReplyRepository replyRepository;

	@Mock
	private RetweetRepository retweetRepository;

	private CleanupService cleanupService;

	@BeforeEach
	void setUp() throws IOException {
		this.cleanupService = new CleanupService(this.tweetService, this.followRepository, this.likeRepository,
				this.replyRepository, this.retweetRepository);
		Properties settings = PropertiesLoaderUtils.loadProperties(new FileSystemResource("src/main/resources/application.properties"));
		ReflectionTestUtils.setField(this.cleanupService, "schedulerPoolSize",
				Integer.parseInt(settings.getProperty("app.cleanup.scheduler.pool-size")));
		ReflectionTestUtils.setField(this.cleanupService, "schedulerQueueCapacity",
				Integer.parseInt(settings.getProperty("app.cleanup.scheduler.queue-capacity")));
		ReflectionTestUtils.setField(this.cleanupService, "schedulerInitialDelayHours",
				Long.parseLong(settings.getProperty("app.cleanup.scheduler.initial-delay-hours")));
		ReflectionTestUtils.setField(this.cleanupService, "rejectedFollowRequestsPeriodHours",
				Long.parseLong(settings.getProperty("app.cleanup.rejected-follow-requests.period-hours")));
		ReflectionTestUtils.setField(this.cleanupService, "orphanLikesPeriodHours",
				Long.parseLong(settings.getProperty("app.cleanup.orphan-likes.period-hours")));
		ReflectionTestUtils.setField(this.cleanupService, "orphanRepliesPeriodHours",
				Long.parseLong(settings.getProperty("app.cleanup.orphan-replies.period-hours")));
		ReflectionTestUtils.setField(this.cleanupService, "orphanRetweetsPeriodHours",
				Long.parseLong(settings.getProperty("app.cleanup.orphan-retweets.period-hours")));
		ReflectionTestUtils.setField(this.cleanupService, "self", this.cleanupService);
	}

	@Test
	void shippedSchedulerStartsAllFourJobs() {
		ReflectionTestUtils.setField(this.cleanupService, "schedulerInitialDelayHours", 0L);
		when(this.followRepository.findByStatus("REJECTED")).thenReturn(Flux.empty());
		when(this.likeRepository.findAll()).thenReturn(Flux.empty());
		when(this.replyRepository.findAll()).thenReturn(Flux.empty());
		when(this.retweetRepository.findAll()).thenReturn(Flux.empty());
		this.cleanupService.startCleanupTasks();
		try {
			verify(this.followRepository, timeout(5000)).findByStatus("REJECTED");
			verify(this.likeRepository, timeout(5000)).findAll();
			verify(this.replyRepository, timeout(5000)).findAll();
			verify(this.retweetRepository, timeout(5000)).findAll();
		}
		finally {
			this.cleanupService.shutdownScheduler();
		}
	}

	@Test
	void unavailableTimerSlotAbortsStartupAndReleasesTheScheduler() {
		ReflectionTestUtils.setField(this.cleanupService, "schedulerPoolSize", 1);
		ReflectionTestUtils.setField(this.cleanupService, "schedulerQueueCapacity", 1);
		assertThatThrownBy(this.cleanupService::startCleanupTasks).isInstanceOf(RejectedExecutionException.class);
		Scheduler scheduler = (Scheduler) ReflectionTestUtils.getField(this.cleanupService, "scheduler");
		assertThat(scheduler).isNotNull();
		assertThat(scheduler.isDisposed()).isTrue();
	}

	@Test
	void startCleanupTasks_wiresScheduler() {
		// Before @PostConstruct the scheduler field is null
		Object before = ReflectionTestUtils.getField(this.cleanupService, "scheduler");
		assertThat(before).isNull();

		this.cleanupService.startCleanupTasks();

		// After startCleanupTasks the scheduler field must be a non-null Scheduler
		Object after = ReflectionTestUtils.getField(this.cleanupService, "scheduler");
		assertThat(after).isNotNull().isInstanceOf(Scheduler.class);

		// Clean up so test threads don't linger
		this.cleanupService.shutdownScheduler();
	}

	@Test
	void shutdownScheduler_disposesScheduler() {
		this.cleanupService.startCleanupTasks();

		Scheduler scheduler = (Scheduler) ReflectionTestUtils.getField(this.cleanupService, "scheduler");
		assertThat(scheduler).isNotNull();
		assertThat(scheduler.isDisposed()).isFalse();

		this.cleanupService.shutdownScheduler();

		assertThat(scheduler.isDisposed()).isTrue();
	}

	@Test
	void startCleanupTasks_customPoolSize_schedulerNonNull() {
		// Custom pool size is applied via @Value; verify scheduler is wired regardless
		ReflectionTestUtils.setField(this.cleanupService, "schedulerPoolSize", 3);
		ReflectionTestUtils.setField(this.cleanupService, "schedulerQueueCapacity", 6);

		this.cleanupService.startCleanupTasks();

		Object after = ReflectionTestUtils.getField(this.cleanupService, "scheduler");
		assertThat(after).isNotNull().isInstanceOf(Scheduler.class);

		this.cleanupService.shutdownScheduler();
	}

}
