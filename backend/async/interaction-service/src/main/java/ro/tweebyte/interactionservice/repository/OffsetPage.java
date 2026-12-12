/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.Sort;

/**
 * Preserves the requested row offset, including offsets between page boundaries.
 *
 * @param offset zero-based row offset
 * @param size maximum number of rows
 * @author Tweebyte contributors
 */
record OffsetPage(long offset, int size) implements Pageable {
	OffsetPage {
		if (offset < 0 || size < 1) {
			throw new IllegalArgumentException("Invalid offset or page size");
		}
	}

	@Override
	public int getPageNumber() {
		return Math.toIntExact(this.offset / this.size);
	}

	@Override
	public int getPageSize() {
		return this.size;
	}

	@Override
	public long getOffset() {
		return this.offset;
	}

	@Override
	public Sort getSort() {
		return Sort.unsorted();
	}

	@Override
	public Pageable next() {
		return new OffsetPage(Math.addExact(this.offset, this.size), this.size);
	}

	@Override
	public Pageable previousOrFirst() {
		return new OffsetPage(Math.max(0, this.offset - this.size), this.size);
	}

	@Override
	public Pageable first() {
		return new OffsetPage(0, this.size);
	}

	@Override
	public Pageable withPage(int page) {
		return new OffsetPage(Math.multiplyExact((long) page, this.size), this.size);
	}

	@Override
	public boolean hasPrevious() {
		return this.offset > 0;
	}
}
